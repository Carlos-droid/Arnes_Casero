from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness7.contracts import RegressionRecord
from harness7.crypto import (
    canonical_json_bytes,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.store import connect_sqlite

LEARNING_DDL = """
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    criterion_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    root_cause TEXT NOT NULL,
    policy_gap INTEGER NOT NULL CHECK (policy_gap IN (0, 1)),
    proposed_rule TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS regressions (
    regression_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    criterion_id TEXT NOT NULL,
    regression_file TEXT NOT NULL,
    regression_sha256 TEXT NOT NULL,
    reproduced_before_fix INTEGER NOT NULL CHECK (reproduced_before_fix IN (0, 1)),
    passed_after_fix INTEGER NOT NULL CHECK (passed_after_fix IN (0, 1)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (incident_id) REFERENCES incidents(incident_id)
);
"""


class LearningError(ValueError):
    """Error de validación o persistencia en aprendizaje gobernado."""


@dataclass(frozen=True)
class RegressionRunOutcome:
    regression_id: str
    passed: bool
    observed: dict[str, Any]
    expected: dict[str, Any]
    regression_sha256: str


def run_regression_case(
    regression_path: Path,
    evaluator: Callable[[dict[str, Any]], dict[str, Any]],
) -> RegressionRunOutcome:
    """Ejecuta de forma determinista un caso de regresión JSON."""
    if not regression_path.is_file():
        raise LearningError(f"Caso de regresión no encontrado: {regression_path}")
    raw_bytes = regression_path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    regression_id = str(data["regression_id"])
    input_payload = dict(data["input"])
    expected = dict(data["expected"])
    observed = evaluator(input_payload)
    return RegressionRunOutcome(
        regression_id=regression_id,
        passed=(observed == expected),
        observed=observed,
        expected=expected,
        regression_sha256=sha256_hex(raw_bytes),
    )


class LearningRegistry:
    """
    Registro gobernado de incidentes, regresiones ejecutables y memoria de errores.
    Regla 4: error_memory.json es estrictamente advisory_only y nunca modifica
    TrustPolicy ni AcceptanceCatalog.
    Regla 5: todo fallo corregido deja un caso de regresión ejecutable; solo una
    laguna de política añade una regla.
    """

    def __init__(self, *, db_path: Path, regressions_dir: Path) -> None:
        self._db_path = db_path
        self._regressions_dir = regressions_dir
        self._regressions_dir.mkdir(parents=True, exist_ok=True)
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.executescript(LEARNING_DDL)
        finally:
            conn.close()

    def record_incident(
        self,
        *,
        run_id: str,
        criterion_id: str,
        summary: str,
        root_cause: str,
        policy_gap: bool = False,
        proposed_rule: str | None = None,
        incident_id: str | None = None,
    ) -> str:
        """Registra un incidente. Solo permite proposed_rule si policy_gap=True."""
        if proposed_rule is not None and not policy_gap:
            raise LearningError(
                "Regla 5: solo una laguna de política (policy_gap=True) "
                "puede proponer una regla nueva"
            )
        inc_id = incident_id or f"inc-{uuid.uuid4().hex[:12]}"
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, run_id, criterion_id, summary,
                        root_cause, policy_gap, proposed_rule, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        inc_id,
                        run_id,
                        criterion_id,
                        summary,
                        root_cause,
                        1 if policy_gap else 0,
                        proposed_rule,
                        now_z,
                    ),
                )
        finally:
            conn.close()
        return inc_id

    def create_regression_case(
        self,
        *,
        incident_id: str,
        criterion_id: str,
        input_payload: dict[str, Any],
        expected_output: dict[str, Any],
        reproduced_before_fix: bool,
        passed_after_fix: bool,
        regression_id: str | None = None,
    ) -> tuple[str, Path, str]:
        """Materializa un caso de regresión determinista en evals/regressions/."""
        reg_id = regression_id or f"reg-{uuid.uuid4().hex[:12]}"
        now_z = utc_now_z()
        case_doc: dict[str, Any] = {
            "schema_version": "1.0.0",
            "regression_id": reg_id,
            "incident_id": incident_id,
            "criterion_id": criterion_id,
            "input": input_payload,
            "expected": expected_output,
            "reproduced_before_fix": reproduced_before_fix,
            "passed_after_fix": passed_after_fix,
            "created_at": now_z,
        }
        raw_bytes = canonical_json_bytes(case_doc)
        reg_sha = sha256_hex(raw_bytes)
        reg_path = self._regressions_dir / f"{reg_id}.json"
        reg_path.write_bytes(raw_bytes)

        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO regressions (
                        regression_id, incident_id, criterion_id, regression_file,
                        regression_sha256, reproduced_before_fix,
                        passed_after_fix, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        reg_id,
                        incident_id,
                        criterion_id,
                        reg_path.as_posix(),
                        reg_sha,
                        1 if reproduced_before_fix else 0,
                        1 if passed_after_fix else 0,
                        now_z,
                    ),
                )
        finally:
            conn.close()
        return reg_id, reg_path, reg_sha

    def export_error_memory(self, output_path: Path) -> tuple[Path, str]:
        """Exporta error_memory.json estrictamente advisory_only (Regla 4)."""
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            inc_rows = conn.execute(
                """
                SELECT incident_id, run_id, criterion_id, summary,
                       root_cause, policy_gap, proposed_rule, created_at
                FROM incidents
                ORDER BY created_at ASC, incident_id ASC
                """
            ).fetchall()
            reg_rows = conn.execute(
                """
                SELECT regression_id, incident_id, criterion_id, regression_file,
                       regression_sha256, reproduced_before_fix, passed_after_fix
                FROM regressions
                ORDER BY created_at ASC, regression_id ASC
                """
            ).fetchall()
        finally:
            conn.close()

        doc: dict[str, Any] = {
            "schema_version": "1.0.0",
            "advisory_only": True,
            "can_modify_trust_policy": False,
            "can_modify_acceptance_catalog": False,
            "can_override_critical_block": False,
            "exported_at": utc_now_z(),
            "incidents": [
                {
                    "incident_id": str(r["incident_id"]),
                    "run_id": str(r["run_id"]),
                    "criterion_id": str(r["criterion_id"]),
                    "summary": str(r["summary"]),
                    "root_cause": str(r["root_cause"]),
                    "policy_gap": bool(r["policy_gap"]),
                    "proposed_rule": (
                        None if r["proposed_rule"] is None else str(r["proposed_rule"])
                    ),
                    "created_at": str(r["created_at"]),
                }
                for r in inc_rows
            ],
            "regressions": [
                {
                    "regression_id": str(r["regression_id"]),
                    "incident_id": str(r["incident_id"]),
                    "criterion_id": str(r["criterion_id"]),
                    "regression_file": str(r["regression_file"]),
                    "regression_sha256": str(r["regression_sha256"]),
                    "reproduced_before_fix": bool(r["reproduced_before_fix"]),
                    "passed_after_fix": bool(r["passed_after_fix"]),
                }
                for r in reg_rows
            ],
        }
        raw_bytes = canonical_json_bytes(doc)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(raw_bytes)
        return output_path, sha256_hex(raw_bytes)

    def build_signed_regression_record(
        self,
        *,
        run_id: str,
        attempt_id: int,
        incident_id: str,
        regression_id: str,
        criterion_id: str,
        regression_file: Path,
        error_memory_file: Path,
        reproduced_before_fix: bool,
        passed_after_fix: bool,
        controller_private_key_hex: str,
    ) -> RegressionRecord:
        """Construye y firma un RegressionRecord para acreditación T08 (L-01)."""
        if not regression_file.is_file() or not error_memory_file.is_file():
            raise LearningError(
                "regression_file y error_memory_file deben existir en disco"
            )
        reg_sha = sha256_hex(regression_file.read_bytes())
        mem_bytes = error_memory_file.read_bytes()
        mem_doc = json.loads(mem_bytes.decode("utf-8"))
        advisory_only = (
            mem_doc.get("advisory_only") is True
            and mem_doc.get("can_modify_trust_policy") is False
            and mem_doc.get("can_modify_acceptance_catalog") is False
        )
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "record_id": f"l01-{uuid.uuid4().hex[:12]}",
            "run_id": run_id,
            "attempt_id": attempt_id,
            "incident_id": incident_id,
            "regression_id": regression_id,
            "criterion_id": criterion_id,
            "regression_file": regression_file.as_posix(),
            "regression_sha256": reg_sha,
            "error_memory_sha256": sha256_hex(mem_bytes),
            "advisory_only": advisory_only,
            "reproduced_before_fix": reproduced_before_fix,
            "passed_after_fix": passed_after_fix,
            "recorded_at": utc_now_z(),
        }
        sig_hex = sign_attestation(payload, controller_private_key_hex)
        return RegressionRecord.model_validate({**payload, "signature_hex": sig_hex})
