from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from harness7.canonical.sqlite_row import (
    RowProjectionSpec,
    read_and_digest_sqlite_projection,
)
from harness7.contracts import (
    ArtifactKind,
    ArtifactRef,
    AttestationStatement,
    StateObservation,
)
from harness7.crypto import (
    canonical_json_bytes,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.store import ArtifactStore

_ALLOWED_DML_PREFIX_RE = re.compile(
    r"^\s*(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b", re.IGNORECASE
)
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(ATTACH|DETACH|PRAGMA|VACUUM|CREATE|DROP|ALTER|LOAD_EXTENSION|TRIGGER)\b"
    r"|--|/\*",
    re.IGNORECASE,
)


class SqliteAdapterError(RuntimeError):
    """Error operativo o de seguridad en el adaptador SQLite."""


@dataclass(frozen=True)
class SqliteMutationOp:
    """Operación DML parametrizada permitida sobre una copia de trabajo SQLite."""

    sql: str
    params: tuple[object, ...] = ()


def validate_dml_statement(sql: str) -> str:
    """Valida que la sentencia sea un único DML (INSERT/UPDATE/DELETE) seguro."""
    stripped = sql.strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if not stripped or ";" in stripped:
        raise SqliteAdapterError(
            "Solo se admite una única sentencia SQL sin punto y coma intermedio"
        )
    if _FORBIDDEN_SQL_RE.search(stripped):
        raise SqliteAdapterError(f"Sentencia SQL prohibida en sandbox: {stripped!r}")
    if not _ALLOWED_DML_PREFIX_RE.match(stripped):
        raise SqliteAdapterError(
            f"Solo se permiten sentencias DML (INSERT/UPDATE/DELETE): {stripped!r}"
        )
    return stripped


class SqliteWorkingCopyAdapter:
    """Adaptador transaccional sobre copia de trabajo SQLite con sqlite-row/1."""

    def __init__(self, workspace_root: Path) -> None:
        self._workspace_root = workspace_root.resolve()
        self._workspace_root.mkdir(parents=True, exist_ok=True)

    def _resolve_in_workspace(self, rel_path: str) -> Path:
        if not rel_path or "\x00" in rel_path:
            raise SqliteAdapterError(f"Ruta SQLite inválida: {rel_path!r}")
        resolved = (self._workspace_root / rel_path).resolve()
        try:
            resolved.relative_to(self._workspace_root)
        except ValueError as exc:
            raise SqliteAdapterError(
                f"Escape de workspace prohibido: {rel_path!r}"
            ) from exc
        return resolved

    def create_working_copy(self, source_db: Path, dest_rel_path: str) -> Path:
        """Crea una copia de trabajo aislada de la base SQLite origen."""
        if not source_db.is_file():
            raise SqliteAdapterError(f"Base SQLite origen no existe: {source_db}")
        dest = self._resolve_in_workspace(dest_rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_db, dest)
        return dest

    def apply_mutations_tx(
        self,
        rel_path: str,
        operations: Sequence[SqliteMutationOp],
        spec: RowProjectionSpec,
    ) -> tuple[int, str]:
        """Aplica mutaciones DML en una transacción atómica y devuelve digest."""
        db_path = self._resolve_in_workspace(rel_path)
        if not db_path.is_file():
            raise SqliteAdapterError(f"Base SQLite no encontrada: {rel_path}")

        validated = [(validate_dml_statement(op.sql), op.params) for op in operations]
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        total_rows = 0
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for sql_stmt, params in validated:
                    cur = conn.execute(sql_stmt, params)
                    if cur.rowcount > 0:
                        total_rows += cur.rowcount
                conn.execute("COMMIT")
            except Exception as exc:
                conn.execute("ROLLBACK")
                raise SqliteAdapterError(
                    f"Mutación SQLite abortada con rollback: {exc}"
                ) from exc
        finally:
            conn.close()

        digest = read_and_digest_sqlite_projection(db_path, spec)
        return total_rows, digest

    def precompute_expected_target_digest(
        self,
        source_db: Path,
        operations: Sequence[SqliteMutationOp],
        spec: RowProjectionSpec,
    ) -> str:
        """Simula las mutaciones sobre una copia efímera para precalcular digest."""
        if not source_db.is_file():
            raise SqliteAdapterError(f"Base SQLite origen no existe: {source_db}")
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_adapter = SqliteWorkingCopyAdapter(Path(tmp_dir))
            tmp_adapter.create_working_copy(source_db, "preview.db")
            _, digest = tmp_adapter.apply_mutations_tx("preview.db", operations, spec)
            return digest


class SqliteStateObserver:
    """Observador independiente que firma STATE_OBSERVATION con sqlite-row/1."""

    def __init__(
        self,
        *,
        signer_id: str,
        key_id: str,
        private_key_hex: str,
    ) -> None:
        self._signer_id = signer_id
        self._key_id = key_id
        self._private_key_hex = private_key_hex

    def observe(
        self,
        *,
        db_path: Path,
        spec: RowProjectionSpec,
        campaign_id: str,
        run_id: str,
        attempt_id: int,
        candidate_seq: int,
        call_id: str,
        subject_base_digest: str,
        moment: Literal["BEFORE", "AFTER"],
        store: ArtifactStore | None = None,
        store_key: str | None = None,
        observed_at: str | None = None,
    ) -> tuple[StateObservation, AttestationStatement, ArtifactRef | None]:
        """Lee la proyección SQLite en solo lectura y firma STATE_OBSERVATION."""
        if not db_path.is_file():
            raise SqliteAdapterError(f"Base SQLite ausente para observar: {db_path}")

        obs_ts = observed_at or utc_now_z()
        digest = read_and_digest_sqlite_projection(db_path, spec)
        obs_id = f"obs-{moment.lower()}-{uuid.uuid4().hex[:12]}"

        obs_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "observation_id": obs_id,
            "run_id": run_id,
            "attempt_id": attempt_id,
            "candidate_seq": candidate_seq,
            "moment": moment,
            "observed_at": obs_ts,
            "subject_type": "DATABASE",
            "resource_id": spec.table,
            "projection_id": spec.projection_id,
            "canonicalization_version": "sqlite-row/1",
            "state_digest": digest,
            "read_consistency": "SNAPSHOT",
        }
        obs_sig = sign_attestation(obs_without_sig, self._private_key_hex)
        observation = StateObservation.model_validate(
            {**obs_without_sig, "signature_hex": obs_sig}
        )

        raw_bytes = canonical_json_bytes(json.loads(observation.model_dump_json()))
        art_sha = sha256_hex(raw_bytes)
        signed_ts = utc_now_z()
        att_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "attestation_format": "harness7-attestation/1",
            "artifact_id": obs_id,
            "artifact_kind": ArtifactKind.STATE_OBSERVATION.value,
            "artifact_sha256": art_sha,
            "signer_id": self._signer_id,
            "key_id": self._key_id,
            "campaign_id": campaign_id,
            "run_id": run_id,
            "attempt_id": attempt_id,
            "call_id": call_id,
            "candidate_seq": candidate_seq,
            "subject_digest": subject_base_digest,
            "observed_at": obs_ts,
            "signed_at": signed_ts,
        }
        att_sig = sign_attestation(att_without_sig, self._private_key_hex)
        att = AttestationStatement.model_validate(
            {**att_without_sig, "signature_hex": att_sig}
        )

        ref: ArtifactRef | None = None
        if store is not None:
            key = store_key or f"{run_id}/{obs_id}"
            store.write_artifact(key, raw_bytes, att)
            ref = ArtifactRef(
                artifact_id=obs_id,
                kind=ArtifactKind.STATE_OBSERVATION,
                store_key=key,
                sha256=art_sha,
                size_bytes=len(raw_bytes),
                media_type="application/json",
                producer_id=self._signer_id,
            )

        return observation, att, ref
