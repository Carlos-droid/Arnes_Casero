from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from harness7.adapters.files import FileWorkingCopyAdapter
from harness7.agentfixer import AgentFixerReport
from harness7.contracts import CriterionVerdict
from harness7.crypto import canonical_json_bytes, sha256_hex
from harness7.learning import LearningRegistry
from harness7.plugins import PluginLoader
from harness7.telemetry import TelemetryEmitter, TelemetrySummary
from plugins.hermes_dory.fixer import diagnose_hermes_dory_failures
from plugins.hermes_dory.ontology import load_ontology
from plugins.hermes_dory.oracles import (
    validate_spec_contract,
    verify_no_forbidden_side_effects,
    verify_pilot_output_integrity,
)
from plugins.hermes_dory.schema import (
    DoryPilotOutput,
    HermesDorySpec,
    build_reference_output,
)


@dataclass(frozen=True)
class DoryPilotResult:
    run_id: str
    passed: bool
    attempts: int
    verify_returns: int
    output_path: Path | None
    verdicts: dict[str, str]
    fixer_reports: tuple[AgentFixerReport, ...]
    telemetry: TelemetrySummary
    acceptance_level: Literal["advisory_structural"] = "advisory_structural"


def run_dory_pilot(
    spec: HermesDorySpec,
    *,
    run_id: str,
    trace_id: str,
    work_dir: Path,
    telemetry_dir: Path,
    manifest_path: Path,
    pinned_manifest_sha256: str,
    inject_first_attempt_fault: bool = False,
    max_attempts: int = 2,
) -> DoryPilotResult:
    """
    Ejecuta DORY-PILOT-01 en sandbox local sin red:
    PLAN (HD-01) -> BUILD (FileWorkingCopyAdapter) -> VERIFY (relectura de disco
    HD-02 + HD-03 + AgentFixer advisory) -> return -> BUILD.
    """
    tel_resolved = telemetry_dir.resolve()
    work_resolved = work_dir.resolve()
    if tel_resolved == work_resolved or work_resolved in tel_resolved.parents:
        raise ValueError("Regla 7: telemetry_dir no puede ubicarse dentro de work_dir")

    loaded = PluginLoader(
        pinned_manifest_hashes={"hermes_dory": pinned_manifest_sha256}
    ).load(manifest_path)

    ont = load_ontology()
    emitter = TelemetryEmitter(
        output_dir=telemetry_dir,
        editable_workspace=work_dir,
        trace_id=trace_id,
        run_id=run_id,
    )
    spec_sha = sha256_hex(canonical_json_bytes(json.loads(spec.model_dump_json())))

    t_plan = time.monotonic()
    hd01 = validate_spec_contract(spec)
    verdicts: dict[str, str] = {
        "HD-01": hd01.verdict.value,
        "HD-02": CriterionVerdict.NO_EVIDENCE.value,
        "HD-03": CriterionVerdict.NO_EVIDENCE.value,
    }
    if hd01.verdict != CriterionVerdict.PASS:
        cats = sorted({d.category for d in hd01.detections})
        emitter.emit(
            event_type="PILOT_ABORTED",
            phase="PLAN",
            attempt_id=0,
            candidate_seq=0,
            status="FAIL",
            duration_ms=(time.monotonic() - t_plan) * 1000.0,
            details={"reason": hd01.reason, "categories": cats},
        )
        summary = emitter.write_summary(
            package_id=spec.task_ref,
            package_sha256=spec_sha,
            runtime_host="LOCAL_SANDBOX",
            skip_direct_api=True,
            attempts=0,
            verify_returns=0,
            final_core_verdict="FAIL",
            extra={
                "acceptance_level": "advisory_structural",
                "verdicts": verdicts,
            },
        )
        return DoryPilotResult(
            run_id=run_id,
            passed=False,
            attempts=0,
            verify_returns=0,
            output_path=None,
            verdicts=verdicts,
            fixer_reports=(),
            telemetry=summary,
        )

    emitter.emit(
        event_type="PILOT_PLAN_VERIFIED",
        phase="PLAN",
        attempt_id=0,
        candidate_seq=0,
        status="PASS",
        duration_ms=(time.monotonic() - t_plan) * 1000.0,
        details={
            "task_ref": spec.task_ref,
            "item_count": len(spec.items),
            "manifest_sha256": loaded.manifest_sha256,
            "hd01_verdict": hd01.verdict.value,
        },
    )

    adapter = FileWorkingCopyAdapter(work_dir)
    ops_dir = tel_resolved / "ops"
    output_filename = "dory_pilot_output.json"
    output_path = work_dir / output_filename

    attempts = 0
    verify_returns = 0
    passed = False
    fixer_reports: list[AgentFixerReport] = []

    for attempt in range(1, max(1, max_attempts) + 1):
        attempts = attempt
        drop_last = inject_first_attempt_fault and attempt == 1
        t_build = time.monotonic()
        candidate = build_reference_output(spec, drop_last=drop_last)
        raw_bytes = canonical_json_bytes(json.loads(candidate.model_dump_json()))
        adapter.write_atomic(output_filename, raw_bytes)
        emitter.emit(
            event_type="PILOT_BUILD_COMPLETED",
            phase="BUILD",
            attempt_id=attempt,
            candidate_seq=attempt,
            status="DONE",
            duration_ms=(time.monotonic() - t_build) * 1000.0,
            details={
                "output_sha256": candidate.output_sha256,
                "record_count": len(candidate.records),
                "injected_fault": drop_last,
            },
        )

        t_ver = time.monotonic()
        reloaded = DoryPilotOutput.model_validate_json(
            output_path.read_text(encoding="utf-8")
        )
        hd02 = verify_pilot_output_integrity(spec, reloaded)
        hd03 = verify_no_forbidden_side_effects(work_dir, ontology=ont)
        verdicts["HD-02"] = hd02.verdict.value
        verdicts["HD-03"] = hd03.verdict.value

        if (
            hd02.verdict == CriterionVerdict.PASS
            and hd03.verdict == CriterionVerdict.PASS
        ):
            passed = True
            emitter.emit(
                event_type="PILOT_VERIFY_PASSED",
                phase="VERIFY",
                attempt_id=attempt,
                candidate_seq=attempt,
                status="PASS",
                duration_ms=(time.monotonic() - t_ver) * 1000.0,
                details={
                    "hd02_verdict": hd02.verdict.value,
                    "hd03_verdict": hd03.verdict.value,
                    "output_sha256": reloaded.output_sha256,
                },
            )
            break

        all_dets = list(hd02.detections) + list(hd03.detections)
        failed_criteria: list[str] = []
        if hd02.verdict != CriterionVerdict.PASS:
            failed_criteria.append("HD-02")
        if hd03.verdict != CriterionVerdict.PASS:
            failed_criteria.append("HD-03")
        cats = sorted({d.category for d in all_dets})

        ops_dir.mkdir(parents=True, exist_ok=True)
        registry = LearningRegistry(
            db_path=ops_dir / "learning.sqlite",
            regressions_dir=ops_dir / "regressions",
        )
        report = diagnose_hermes_dory_failures(
            run_id=run_id,
            detections=all_dets,
            learning_registry=registry,
            criterion_id=failed_criteria[0] if failed_criteria else "HD-02",
        )
        fixer_reports.append(report)
        emitter.emit(
            event_type="PILOT_VERIFY_FAILED",
            phase="VERIFY",
            attempt_id=attempt,
            candidate_seq=attempt,
            status="FAIL",
            duration_ms=(time.monotonic() - t_ver) * 1000.0,
            details={
                "failed_criteria": failed_criteria,
                "categories": cats,
                "diagnosis_advisory_only": all(
                    r.advisory_only for r in report.recommendations
                ),
            },
        )
        if attempt < max_attempts:
            verify_returns += 1
            emitter.emit(
                event_type="PILOT_RETURN_TO_BUILD",
                phase="VERIFY",
                attempt_id=attempt,
                candidate_seq=attempt,
                status="RETURNED",
                details={"reason": ",".join(cats)},
            )
        else:
            emitter.emit(
                event_type="PILOT_ABORTED",
                phase="VERIFY",
                attempt_id=attempt,
                candidate_seq=attempt,
                status="FAIL",
                details={"reason": "max_attempts_exhausted", "categories": cats},
            )

    summary = emitter.write_summary(
        package_id=spec.task_ref,
        package_sha256=spec_sha,
        runtime_host="LOCAL_SANDBOX",
        skip_direct_api=True,
        attempts=attempts,
        verify_returns=verify_returns,
        final_core_verdict="PASS" if passed else "FAIL",
        extra={
            "acceptance_level": "advisory_structural",
            "verdicts": verdicts,
        },
    )
    return DoryPilotResult(
        run_id=run_id,
        passed=passed,
        attempts=attempts,
        verify_returns=verify_returns,
        output_path=output_path if output_path.is_file() else None,
        verdicts=verdicts,
        fixer_reports=tuple(fixer_reports),
        telemetry=summary,
    )
