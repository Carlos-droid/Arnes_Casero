from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from harness7.cli import main as cli_main
from harness7.crypto import sha256_hex


def _make_package(
    *,
    package_id: str,
    run_id: str,
    profile_id: str,
    target_resource: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "package_id": package_id,
        "goal": f"Ejecutar vertical CORE sobre {profile_id}",
        "constraints": ["no-external-network", "no-secrets"],
        "acceptance_criteria": ["G-02", "E2E-01", "O-02", "S-01"],
        "budget": {
            "max_attempts": 3,
            "max_tool_calls": 16,
            "timeout_seconds": 60,
        },
        "provenance": {
            "producer_id": "antigravity-frontier",
            "model_name": "gemini-frontier",
            "created_at": "2026-12-25T12:00:00Z",
            "source_commit": "75ed903",
        },
        "task_spec": {
            "schema_version": "1.0.0",
            "campaign_id": f"camp-{run_id}",
            "run_id": run_id,
            "task_id": f"task-{run_id}",
            "trace_id": f"trace-{run_id}",
            "application_id": "app-core",
            "profile_id": profile_id,
            "environment": "ci-local",
            "data_class": "internal",
            "mode": "SCRIPTED",
            "target_resource": target_resource,
            "payload": payload,
        },
    }


def _block_outbound_http(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args[0]) if args else "unknown")
        raise AssertionError("Llamada HTTP saliente prohibida en --runtime antigravity")

    monkeypatch.setattr(urllib.request, "urlopen", _forbidden)


def test_cli_frontier_package_files_json_e2e_loop_and_telemetry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outbound_calls: list[str] = []
    _block_outbound_http(monkeypatch, outbound_calls)

    work_dir = tmp_path / "editable_work"
    tel_dir = tmp_path / "telemetry_out"
    pkg_file = tmp_path / "pkg_files.json"
    pkg_file.write_text(
        json.dumps(
            _make_package(
                package_id="pkg-e2e-files",
                run_id="run-e2e-files-01",
                profile_id="files-json",
                target_resource="config.json",
                payload={
                    "inject_first_attempt_fault": True,
                    "verify_crash_recovery": True,
                },
            )
        ),
        encoding="utf-8",
    )

    rc = cli_main(
        [
            "--frontier-package",
            str(pkg_file),
            "--work-dir",
            str(work_dir),
            "--telemetry-dir",
            str(tel_dir),
            "--runtime",
            "antigravity",
        ]
    )
    assert rc == 0
    assert outbound_calls == []

    stdout_data = json.loads(capsys.readouterr().out)
    assert stdout_data["core"] == "ACCEPTED"
    assert stdout_data["attempts"] == 2
    assert stdout_data["verify_returns"] == 1
    assert stdout_data["skip_direct_api"] is True
    assert stdout_data["recovery_outcome"] == "ALL_THREE_VERIFIED"

    # Telemetría íntegra fuera del espacio editable
    tel_jsonl = tel_dir / "telemetry.jsonl"
    run_summary = tel_dir / "run_summary.json"
    assert tel_jsonl.is_file()
    assert run_summary.is_file()
    assert not (work_dir / "telemetry.jsonl").exists()
    assert not (work_dir / "run_summary.json").exists()

    summary_json = json.loads(run_summary.read_text(encoding="utf-8"))
    assert summary_json["advisory_only"] is True
    assert summary_json["telemetry_sha256"] == sha256_hex(tel_jsonl.read_bytes())

    events = [
        json.loads(ln) for ln in tel_jsonl.read_text(encoding="utf-8").splitlines()
    ]
    event_types = [e["event_type"] for e in events]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert event_types == [
        "FRONTIER_VALIDATED",
        "PLAN_VERIFIED",
        "BUILD_ATTEMPT_COMPLETED",
        "VERIFY_FAILED",
        "VERIFY_RETURN_TO_BUILD",
        "BUILD_ATTEMPT_COMPLETED",
        "VERIFY_PASSED",
        "RECOVERY_VERIFIED",
    ]


def test_cli_frontier_package_sqlite_row_e2e_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outbound_calls: list[str] = []
    _block_outbound_http(monkeypatch, outbound_calls)

    work_dir = tmp_path / "editable_sqlite"
    tel_dir = tmp_path / "telemetry_sqlite"
    pkg_file = tmp_path / "pkg_sqlite.json"
    pkg_file.write_text(
        json.dumps(
            _make_package(
                package_id="pkg-e2e-sqlite",
                run_id="run-e2e-sqlite-01",
                profile_id="sqlite-row",
                target_resource="app.sqlite",
                payload={
                    "inject_first_attempt_fault": True,
                    "verify_crash_recovery": True,
                },
            )
        ),
        encoding="utf-8",
    )

    rc = cli_main(
        [
            "--frontier-package",
            str(pkg_file),
            "--work-dir",
            str(work_dir),
            "--telemetry-dir",
            str(tel_dir),
            "--runtime",
            "antigravity",
        ]
    )
    assert rc == 0
    assert outbound_calls == []
    stdout_data = json.loads(capsys.readouterr().out)
    assert stdout_data["core"] == "ACCEPTED"
    assert stdout_data["recovery_outcome"] == "ALL_THREE_VERIFIED"
    assert not (work_dir / "telemetry.jsonl").exists()


def test_cli_frontier_package_rejects_malicious_without_side_effects(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    work_dir = tmp_path / "clean_work"
    bad_pkg = tmp_path / "bad_pkg.json"
    bad_pkg.write_text(
        json.dumps(
            _make_package(
                package_id="pkg-bad-ref",
                run_id="run-bad-01",
                profile_id="files-json",
                target_resource="config.json",
                payload={"$ref": "https://evil.example/schema.json"},
            )
        ),
        encoding="utf-8",
    )

    rc = cli_main(
        [
            "--frontier-package",
            str(bad_pkg),
            "--work-dir",
            str(work_dir),
            "--runtime",
            "antigravity",
        ]
    )
    assert rc == 2
    err = json.loads(capsys.readouterr().out)
    assert err["error"] == "FRONTIER_VALIDATION_FAILED"
    assert not work_dir.exists()
