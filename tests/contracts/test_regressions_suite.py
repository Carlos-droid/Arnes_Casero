from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.frontier import (
    FrontierValidationError,
    validate_frontier_package_bytes,
)
from harness7.learning import run_regression_case
from harness7.recovery import reconcile_unknown_effect
from harness7.telemetry import TelemetryEmitter, TelemetryError
from plugins.hermes_dory.oracles import (
    validate_spec_contract,
    verify_pilot_output_integrity,
)
from plugins.hermes_dory.schema import HermesDorySpec, build_reference_output

REGRESSIONS_DIR = Path(__file__).resolve().parents[2] / "evals" / "regressions"


def _evaluate_regression(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    if kind in {"frontier_reject_remote_ref", "frontier_reject_unknown_version"}:
        raw = json.dumps(payload["package"]).encode("utf-8")
        try:
            validate_frontier_package_bytes(raw)
        except FrontierValidationError as exc:
            msg = str(exc)
            needle = (
                "Referencia externa"
                if kind == "frontier_reject_remote_ref"
                else "schema_version no soportada"
            )
            return {
                "rejected": True,
                "error_contains": needle if needle in msg else msg,
            }
        return {"rejected": False, "error_contains": ""}

    if kind == "telemetry_outside_workspace":
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "workspace"
            work_dir.mkdir()
            sub = str(payload["relative_output_subdir"])
            try:
                TelemetryEmitter(
                    output_dir=work_dir / sub,
                    editable_workspace=work_dir,
                    trace_id="tr-reg",
                    run_id="run-reg",
                )
            except TelemetryError as exc:
                msg = str(exc)
                return {
                    "rejected": True,
                    "error_contains": "Regla 7" if "Regla 7" in msg else msg,
                }
        return {"rejected": False, "error_contains": ""}

    if kind == "recovery_unknown_effect":
        call_id = str(payload["call_id"])
        base_d = raw_bytes_sha256(b"before")
        target_d = raw_bytes_sha256(b"after")
        drift_d = raw_bytes_sha256(b"drift")
        r_not = reconcile_unknown_effect(
            call_id=f"{call_id}-not",
            base_digest=base_d,
            expected_target_digest=target_d,
            observed_digest=base_d,
        )
        r_app = reconcile_unknown_effect(
            call_id=f"{call_id}-app",
            base_digest=base_d,
            expected_target_digest=target_d,
            observed_digest=target_d,
        )
        r_unx = reconcile_unknown_effect(
            call_id=f"{call_id}-unx",
            base_digest=base_d,
            expected_target_digest=target_d,
            observed_digest=drift_d,
        )
        return {
            "not_applied": r_not.outcome == "NOT_APPLIED" and r_not.allow_retry,
            "applied_reconciled": (
                r_app.outcome == "APPLIED_RECONCILED" and not r_app.allow_retry
            ),
            "unexplained_escalated": (
                r_unx.outcome == "UNEXPLAINED_STATE"
                and r_unx.requires_human_escalation
                and not r_unx.allow_retry
            ),
        }

    if kind == "hermes_dory_reject_network":
        spec = HermesDorySpec.model_validate(payload["spec"])
        res = validate_spec_contract(spec)
        return {
            "verdict": res.verdict.value,
            "categories": sorted({d.category for d in res.detections}),
        }

    if kind == "hermes_dory_digest_mismatch":
        spec = HermesDorySpec.model_validate(payload["spec"])
        out = build_reference_output(spec).model_copy(
            update={"output_sha256": str(payload["tampered_output_sha256"])}
        )
        res = verify_pilot_output_integrity(spec, out)
        return {
            "verdict": res.verdict.value,
            "categories": sorted({d.category for d in res.detections}),
        }

    raise AssertionError(f"Tipo de regresión no soportado: {kind}")


def test_all_eval_regression_cases_pass() -> None:
    case_files = sorted(REGRESSIONS_DIR.glob("REG-*.json"))
    assert len(case_files) >= 4, "Deben existir al menos 4 casos REG-*.json"

    for case_file in case_files:
        raw = json.loads(case_file.read_text(encoding="utf-8"))
        kind = str(raw["kind"])

        def _eval(inp: dict[str, Any], k: str = kind) -> dict[str, Any]:
            return _evaluate_regression(k, inp)

        outcome = run_regression_case(case_file, _eval)
        assert outcome.passed, (
            f"Regresión {outcome.regression_id} falló: "
            f"observed={outcome.observed} expected={outcome.expected}"
        )
