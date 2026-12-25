from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness7.crypto import sha256_hex
from plugins.hermes_dory.ontology import load_ontology
from plugins.hermes_dory.runner import run_dory_pilot
from plugins.hermes_dory.schema import HermesDoryInputItem, HermesDorySpec

MANIFEST_PATH = (
    Path(__file__).resolve().parents[2] / "plugins" / "hermes_dory" / "manifest.json"
)


def _sample_spec(*, allow_network: bool = False) -> HermesDorySpec:
    return HermesDorySpec(
        task_ref="DORY-PILOT-01",
        allow_network=allow_network,
        items=[
            HermesDoryInputItem(item_id="i1", source_ref="in/1.txt", value="uno"),
            HermesDoryInputItem(item_id="i2", source_ref="in/2.txt", value="dos"),
            HermesDoryInputItem(item_id="i3", source_ref="in/3.txt", value="tres"),
        ],
    )


def _assert_telemetry_invariants(
    jsonl_path: Path,
    summary_path: Path,
    work_dir: Path,
) -> list[dict[str, object]]:
    ont = load_ontology()
    lines = jsonl_path.read_text(encoding="utf-8").splitlines()
    events: list[dict[str, object]] = [json.loads(ln) for ln in lines]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))

    for ev in events:
        et = str(ev["event_type"])
        assert et in ont.telemetry_events, f"Evento fuera de ontología: {et}"
        details = ev["details"]
        assert isinstance(details, dict)
        req_keys = set(ont.telemetry_events[et])
        assert req_keys <= set(details.keys()), f"Faltan claves en {et}: {req_keys}"

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["advisory_only"] is True
    assert summary["telemetry_sha256"] == sha256_hex(jsonl_path.read_bytes())

    if work_dir.is_dir():
        for forbidden in ont.forbidden_workspace_files:
            assert not (work_dir / forbidden).exists()
    return events


def test_pilot_happy_path(tmp_path: Path) -> None:
    sha = sha256_hex(MANIFEST_PATH.read_bytes())
    work_dir = tmp_path / "work"
    tel_dir = tmp_path / "tel"
    res = run_dory_pilot(
        _sample_spec(),
        run_id="run-hd-happy",
        trace_id="tr-hd-happy",
        work_dir=work_dir,
        telemetry_dir=tel_dir,
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=sha,
    )
    assert res.passed is True
    assert res.attempts == 1
    assert res.verify_returns == 0
    assert res.acceptance_level == "advisory_structural"
    events = _assert_telemetry_invariants(
        res.telemetry.jsonl_path, res.telemetry.summary_path, work_dir
    )
    assert [e["event_type"] for e in events] == [
        "PILOT_PLAN_VERIFIED",
        "PILOT_BUILD_COMPLETED",
        "PILOT_VERIFY_PASSED",
    ]


def test_pilot_fault_diagnosis_and_repair(tmp_path: Path) -> None:
    sha = sha256_hex(MANIFEST_PATH.read_bytes())
    work_dir = tmp_path / "work_repair"
    tel_dir = tmp_path / "tel_repair"
    res = run_dory_pilot(
        _sample_spec(),
        run_id="run-hd-repair",
        trace_id="tr-hd-repair",
        work_dir=work_dir,
        telemetry_dir=tel_dir,
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=sha,
        inject_first_attempt_fault=True,
    )
    assert res.passed is True
    assert res.attempts == 2
    assert res.verify_returns == 1
    assert len(res.fixer_reports) == 1
    assert all(r.advisory_only for r in res.fixer_reports[0].recommendations)

    events = _assert_telemetry_invariants(
        res.telemetry.jsonl_path, res.telemetry.summary_path, work_dir
    )
    assert [e["event_type"] for e in events] == [
        "PILOT_PLAN_VERIFIED",
        "PILOT_BUILD_COMPLETED",
        "PILOT_VERIFY_FAILED",
        "PILOT_RETURN_TO_BUILD",
        "PILOT_BUILD_COMPLETED",
        "PILOT_VERIFY_PASSED",
    ]
    failed_details = events[2]["details"]
    assert isinstance(failed_details, dict)
    assert failed_details["categories"] == ["MISSING_PILOT_ITEM"]


def test_pilot_aborts_in_plan_without_creating_work_dir(tmp_path: Path) -> None:
    sha = sha256_hex(MANIFEST_PATH.read_bytes())
    work_dir = tmp_path / "work_abort"
    tel_dir = tmp_path / "tel_abort"
    res = run_dory_pilot(
        _sample_spec(allow_network=True),
        run_id="run-hd-abort",
        trace_id="tr-hd-abort",
        work_dir=work_dir,
        telemetry_dir=tel_dir,
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=sha,
    )
    assert res.passed is False
    assert not work_dir.exists()
    events = _assert_telemetry_invariants(
        res.telemetry.jsonl_path, res.telemetry.summary_path, work_dir
    )
    assert events[-1]["event_type"] == "PILOT_ABORTED"


def test_pilot_rejects_telemetry_inside_work_dir(tmp_path: Path) -> None:
    sha = sha256_hex(MANIFEST_PATH.read_bytes())
    work_dir = tmp_path / "work_rule7"
    with pytest.raises(ValueError, match="Regla 7"):
        run_dory_pilot(
            _sample_spec(),
            run_id="run-hd-rule7",
            trace_id="tr-hd-rule7",
            work_dir=work_dir,
            telemetry_dir=work_dir / "tel",
            manifest_path=MANIFEST_PATH,
            pinned_manifest_sha256=sha,
        )
    assert not work_dir.exists()

