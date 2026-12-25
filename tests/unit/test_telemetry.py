from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness7.crypto import sha256_hex
from harness7.telemetry import TelemetryEmitter, TelemetryError


def test_telemetry_rejects_output_inside_editable_workspace(tmp_path: Path) -> None:
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()

    with pytest.raises(TelemetryError, match="Regla 7"):
        TelemetryEmitter(
            output_dir=work_dir / "telemetry",
            editable_workspace=work_dir,
            trace_id="tr-1",
            run_id="run-1",
        )

    with pytest.raises(TelemetryError, match="Regla 7"):
        TelemetryEmitter(
            output_dir=work_dir,
            editable_workspace=work_dir,
            trace_id="tr-1",
            run_id="run-1",
        )


def test_telemetry_monotonic_seq_correlation_and_sha256(tmp_path: Path) -> None:
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    tel_dir = tmp_path / "telemetry_outside"

    emitter = TelemetryEmitter(
        output_dir=tel_dir,
        editable_workspace=work_dir,
        trace_id="trace-xyz",
        run_id="run-xyz",
    )
    emitter.emit(
        event_type="FRONTIER_VALIDATED",
        phase="PLAN",
        attempt_id=0,
        candidate_seq=0,
        status="PASS",
        duration_ms=1.25,
    )
    emitter.emit(
        event_type="BUILD_ATTEMPT_COMPLETED",
        phase="BUILD",
        attempt_id=1,
        candidate_seq=1,
        status="PASS",
    )
    summary = emitter.write_summary(
        package_id="pkg-1",
        package_sha256="a" * 64,
        runtime_host="ANTIGRAVITY_HOST",
        skip_direct_api=True,
        attempts=1,
        verify_returns=0,
        final_core_verdict="ACCEPTED",
        recovery_outcome="ALL_THREE_VERIFIED",
    )

    lines = summary.jsonl_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    records = [json.loads(line) for line in lines]
    assert [r["seq"] for r in records] == [1, 2]
    assert all(r["trace_id"] == "trace-xyz" for r in records)
    assert all(r["run_id"] == "run-xyz" for r in records)

    actual_sha = sha256_hex(summary.jsonl_path.read_bytes())
    summary_data = json.loads(summary.summary_path.read_text(encoding="utf-8"))
    assert summary_data["advisory_only"] is True
    assert summary_data["telemetry_sha256"] == actual_sha
    assert summary_data["total_events"] == 2
    assert list(work_dir.iterdir()) == []
