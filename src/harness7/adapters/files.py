from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Literal

from harness7.canonical.file_bytes import raw_bytes_sha256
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


class FileAdapterError(RuntimeError):
    """Error operativo en el adaptador de archivos."""


class FileWorkingCopyAdapter:
    """Adaptador de archivos sobre copia de trabajo con escritura atómica."""

    def __init__(self, workspace_root: Path) -> None:
        self._workspace_root = workspace_root.resolve()
        self._workspace_root.mkdir(parents=True, exist_ok=True)

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    def _resolve_in_workspace(self, rel_path: str) -> Path:
        if not rel_path or "\x00" in rel_path:
            raise FileAdapterError(f"Ruta inválida: {rel_path!r}")
        resolved = (self._workspace_root / rel_path).resolve()
        try:
            resolved.relative_to(self._workspace_root)
        except ValueError as exc:
            raise FileAdapterError(
                f"Escape de workspace prohibido: {rel_path!r}"
            ) from exc
        return resolved

    def create_working_copy(self, source_file: Path, dest_rel_path: str) -> Path:
        """Crea una copia de trabajo aislada desde un archivo base."""
        if not source_file.is_file():
            raise FileAdapterError(f"Archivo origen no existe: {source_file}")
        dest = self._resolve_in_workspace(dest_rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file, dest)
        return dest

    def read_bytes(self, rel_path: str) -> bytes:
        target = self._resolve_in_workspace(rel_path)
        if not target.is_file():
            raise FileAdapterError(f"Archivo no encontrado: {rel_path}")
        return target.read_bytes()

    def write_atomic(self, rel_path: str, content: str | bytes) -> str:
        """Escribe de forma atómica con fsync + replace y devuelve file-bytes/1."""
        target = self._resolve_in_workspace(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8") if isinstance(content, str) else content
        tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}")
        with tmp.open("wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        if sys.platform != "win32":
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        return raw_bytes_sha256(raw)

    @staticmethod
    def precompute_expected_target_digest(content: str | bytes) -> str:
        """Precalcula el digest file-bytes/1 esperado antes de mutar."""
        raw = content.encode("utf-8") if isinstance(content, str) else content
        return raw_bytes_sha256(raw)


class FileStateObserver:
    """Observador independiente que firma STATE_OBSERVATION con file-bytes/1."""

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
        target_file: Path,
        campaign_id: str,
        run_id: str,
        attempt_id: int,
        candidate_seq: int,
        call_id: str,
        resource_id: str,
        subject_base_digest: str,
        moment: Literal["BEFORE", "AFTER"],
        store: ArtifactStore | None = None,
        store_key: str | None = None,
        observed_at: str | None = None,
    ) -> tuple[StateObservation, AttestationStatement, ArtifactRef | None]:
        """Lee target_file, calcula file-bytes/1, firma observación y atestación."""
        if not target_file.is_file():
            raise FileAdapterError(
                f"No se puede observar archivo ausente: {target_file}"
            )

        obs_ts = observed_at or utc_now_z()
        digest = raw_bytes_sha256(target_file.read_bytes())
        obs_id = f"obs-{moment.lower()}-{uuid.uuid4().hex[:12]}"

        obs_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "observation_id": obs_id,
            "run_id": run_id,
            "attempt_id": attempt_id,
            "candidate_seq": candidate_seq,
            "moment": moment,
            "observed_at": obs_ts,
            "subject_type": "FILE",
            "resource_id": resource_id,
            "projection_id": None,
            "canonicalization_version": "file-bytes/1",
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
