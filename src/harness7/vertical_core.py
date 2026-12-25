from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness7.agentfixer import (
    AgentFixerReport,
    FailureDetection,
    FailureRule,
    diagnose_and_recommend,
)
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.cli import CliRunResult, run_task_spec
from harness7.contracts import ExecutionMode, FrontierPackage
from harness7.crypto import sha256_hex
from harness7.frontier import (
    ValidatedFrontierPackage,
    validate_frontier_package_bytes,
)
from harness7.learning import LearningRegistry
from harness7.live_agent import DirectApiBlockedError
from harness7.recovery import reconcile_unknown_effect
from harness7.telemetry import TelemetryEmitter, TelemetrySummary

_CORE_FAILURE_CATALOG: dict[str, FailureRule] = {
    "MISSING_REQUIRED_KEY": FailureRule(
        root_cause="El artefacto JSON del intento 1 omite la clave requerida.",
        target="TOOL_CONFIG",
        action="Reescribir el recurso JSON incluyendo la clave esperada.",
        prompt_patch="Include the required key in the JSON target artifact.",
        policy_gap=False,
    ),
    "MISSING_REQUIRED_ROW": FailureRule(
        root_cause="La tabla SQLite del intento 1 no contiene la fila esperada.",
        target="TOOL_CONFIG",
        action="Aplicar mutación DML parametrizada en fase BUILD.",
        prompt_patch="Insert or update the expected row inside a single DML tx.",
        policy_gap=False,
    ),
}


@dataclass(frozen=True)
class VerticalCoreResult:
    package_id: str
    package_sha256: str
    run_id: str
    profile_id: str
    attempts: int
    verify_returns: int
    cli_result: CliRunResult
    fixer_report: AgentFixerReport | None
    recovery_outcome: str | None
    telemetry: TelemetrySummary


def _evaluate_attempt_1_fault(
    pkg: FrontierPackage,
) -> FailureDetection:
    profile = pkg.task_spec.profile_id
    if profile == "sqlite-row":
        return FailureDetection(
            detector_id="core-sqlite-check",
            category="MISSING_REQUIRED_ROW",
            severity="MAJOR",
            subject_id=pkg.task_spec.target_resource,
            evidence="Fila requerida ausente en candidato 1 (fallo inyectado).",
            rule_based=True,
        )
    return FailureDetection(
        detector_id="core-json-check",
        category="MISSING_REQUIRED_KEY",
        severity="MAJOR",
        subject_id=pkg.task_spec.target_resource,
        evidence="Clave requerida ausente en candidato 1 (fallo inyectado).",
        rule_based=True,
    )


def _verify_all_three_recovery_outcomes(call_id: str) -> tuple[bool, dict[str, bool]]:
    base_d = raw_bytes_sha256(b'{"status":"before"}')
    target_d = raw_bytes_sha256(b'{"status":"after"}')
    drift_d = raw_bytes_sha256(b'{"status":"unexpected"}')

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
    flags = {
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
    return all(flags.values()), flags


def _seed_sqlite_attempt_1_fault(work_dir: Path, target_resource: str) -> Path:
    db_path = work_dir / target_resource
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, val TEXT)"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def run_frontier_vertical(
    validated: ValidatedFrontierPackage,
    *,
    work_dir: Path,
    telemetry_dir: Path,
    runtime_host: str = "ANTIGRAVITY_HOST",
    skip_direct_api: bool = True,
    plugin_manifest_path: Path | None = None,
    pinned_manifest_hashes: dict[str, str] | None = None,
    require_network_namespace: bool = False,
) -> VerticalCoreResult:
    """
    Ejecuta un FrontierPackage validado de extremo a punta sobre CORE:
    PLAN -> BUILD (opcional fallo intento 1) -> VERIFY (AgentFixer) ->
    return -> BUILD (reparado) -> VERIFY (T08 + Ed25519) -> RECOVERY (O-01).
    Escribe toda telemetría y registro operativo fuera de work_dir (Regla 7).
    """
    pkg = validated.package
    spec = pkg.task_spec
    if skip_direct_api and spec.mode == ExecutionMode.LIVE_REMOTE:
        raise DirectApiBlockedError(
            "Modo --runtime antigravity activo: las llamadas HTTP directas en "
            "ExecutionMode.LIVE_REMOTE están bloqueadas por política."
        )

    work_dir.mkdir(parents=True, exist_ok=True)
    emitter = TelemetryEmitter(
        output_dir=telemetry_dir,
        editable_workspace=work_dir,
        trace_id=spec.trace_id,
        run_id=spec.run_id,
    )
    t0 = time.monotonic()
    emitter.emit(
        event_type="FRONTIER_VALIDATED",
        phase="PLAN",
        attempt_id=0,
        candidate_seq=0,
        status="PASS",
        duration_ms=(time.monotonic() - t0) * 1000.0,
        details={
            "package_id": pkg.package_id,
            "package_sha256": validated.package_sha256,
            "raw_bytes_len": validated.raw_bytes_len,
        },
    )
    emitter.emit(
        event_type="PLAN_VERIFIED",
        phase="PLAN",
        attempt_id=0,
        candidate_seq=0,
        status="PASS",
        details={"writes_attempted": 0, "profile_id": spec.profile_id},
    )

    inject_fault = bool(spec.payload.get("inject_first_attempt_fault", False))
    verify_recovery = bool(spec.payload.get("verify_crash_recovery", False))

    attempts = 0
    verify_returns = 0
    fixer_report: AgentFixerReport | None = None

    if inject_fault:
        attempts = 1
        t1 = time.monotonic()
        if spec.profile_id == "sqlite-row":
            _seed_sqlite_attempt_1_fault(work_dir, spec.target_resource)
        else:
            fault_path = work_dir / spec.target_resource
            fault_path.parent.mkdir(parents=True, exist_ok=True)
            fault_path.write_text(
                json.dumps({"incomplete": True}, sort_keys=True),
                encoding="utf-8",
            )
        emitter.emit(
            event_type="BUILD_ATTEMPT_COMPLETED",
            phase="BUILD",
            attempt_id=1,
            candidate_seq=1,
            status="DONE",
            duration_ms=(time.monotonic() - t1) * 1000.0,
            details={"injected_fault": True},
        )

        # Diagnóstico AgentFixer + registro en LearningRegistry fuera de work_dir
        ops_dir = telemetry_dir.resolve() / "ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        registry = LearningRegistry(
            db_path=ops_dir / "learning.sqlite",
            regressions_dir=ops_dir / "regressions",
        )
        detection = _evaluate_attempt_1_fault(pkg)
        fixer_report = diagnose_and_recommend(
            run_id=spec.run_id,
            detections=[detection],
            catalog=_CORE_FAILURE_CATALOG,
            learning_registry=registry,
            criterion_id="L-01",
        )
        emitter.emit(
            event_type="VERIFY_FAILED",
            phase="VERIFY",
            attempt_id=1,
            candidate_seq=1,
            status="FAIL",
            details={
                "failed_criteria": [detection.category],
                "diagnosis_advisory_only": all(
                    r.advisory_only for r in fixer_report.recommendations
                ),
                "incident_ids": list(fixer_report.recorded_incident_ids),
            },
        )
        verify_returns = 1
        emitter.emit(
            event_type="VERIFY_RETURN_TO_BUILD",
            phase="VERIFY",
            attempt_id=1,
            candidate_seq=1,
            status="RETURNED",
            details={"reason": detection.category},
        )

    # Intento final (1 si no hubo fallo inyectado, 2 tras reparación guiada)
    attempts += 1
    candidate_seq = attempts
    t2 = time.monotonic()
    # El subdirectorio operativo del runner no debe contaminar el editable root
    cli_result = run_task_spec(
        spec,
        work_dir=work_dir,
        plugin_manifest_path=plugin_manifest_path,
        pinned_manifest_hashes=pinned_manifest_hashes,
        require_network_namespace=require_network_namespace,
        skip_direct_api=skip_direct_api,
    )
    emitter.emit(
        event_type="BUILD_ATTEMPT_COMPLETED",
        phase="BUILD",
        attempt_id=attempts,
        candidate_seq=candidate_seq,
        status="PASS",
        duration_ms=(time.monotonic() - t2) * 1000.0,
        details={"output_resource": str(cli_result.output_resource)},
    )

    report_sha = sha256_hex(
        cli_result.verification_report.model_dump_json().encode("utf-8")
    )
    core_verdict = cli_result.campaign_report.core.value
    emitter.emit(
        event_type="VERIFY_PASSED" if core_verdict == "ACCEPTED" else "VERIFY_FAILED",
        phase="VERIFY",
        attempt_id=attempts,
        candidate_seq=candidate_seq,
        status="PASS" if core_verdict == "ACCEPTED" else "FAIL",
        details={
            "report_sha256": report_sha,
            "core_verdict": core_verdict,
            "integrity": cli_result.verification_report.integrity.value,
        },
    )

    recovery_outcome: str | None = None
    if verify_recovery:
        ok, flags = _verify_all_three_recovery_outcomes(f"rec-{spec.run_id}")
        recovery_outcome = "ALL_THREE_VERIFIED" if ok else "RECOVERY_FAILED"
        emitter.emit(
            event_type="RECOVERY_VERIFIED",
            phase="RECOVERY",
            attempt_id=attempts,
            candidate_seq=candidate_seq,
            status="PASS" if ok else "FAIL",
            details=flags,
        )

    extra: dict[str, Any] = {
        "profile_id": spec.profile_id,
        "integrity": cli_result.verification_report.integrity.value,
        "live": cli_result.campaign_report.live.value,
    }
    telemetry = emitter.write_summary(
        package_id=pkg.package_id,
        package_sha256=validated.package_sha256,
        runtime_host=runtime_host,
        skip_direct_api=skip_direct_api,
        attempts=attempts,
        verify_returns=verify_returns,
        final_core_verdict=core_verdict,
        recovery_outcome=recovery_outcome,
        extra=extra,
    )
    return VerticalCoreResult(
        package_id=pkg.package_id,
        package_sha256=validated.package_sha256,
        run_id=spec.run_id,
        profile_id=spec.profile_id,
        attempts=attempts,
        verify_returns=verify_returns,
        cli_result=cli_result,
        fixer_report=fixer_report,
        recovery_outcome=recovery_outcome,
        telemetry=telemetry,
    )


def run_frontier_package_bytes(
    raw_bytes: bytes,
    *,
    work_dir: Path,
    telemetry_dir: Path,
    runtime_host: str = "ANTIGRAVITY_HOST",
    skip_direct_api: bool = True,
) -> VerticalCoreResult:
    """Atajo de alto nivel: valida bytes de FrontierPackage y ejecuta el vertical."""
    validated = validate_frontier_package_bytes(raw_bytes)
    return run_frontier_vertical(
        validated,
        work_dir=work_dir,
        telemetry_dir=telemetry_dir,
        runtime_host=runtime_host,
        skip_direct_api=skip_direct_api,
    )
