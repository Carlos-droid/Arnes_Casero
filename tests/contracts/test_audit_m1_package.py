from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from scripts.audit_m1_tools import (
    AUDIT_M1_DIR,
    freeze_r0,
    verify_audit_checksums,
)

EXPECTED_GATES: dict[str, list[str]] = {
    "G1": ["G1-C01", "G1-C02", "G1-C03", "G1-C04"],
    "G2": ["G2-C01", "G2-C02", "G2-C03", "G2-C04"],
    "G3": ["G3-C01", "G3-C02", "G3-C03", "G3-C04"],
    "G4": ["G4-C01", "G4-C02", "G4-C03", "G4-C04", "G4-C05"],
    "G5": ["G5-C01", "G5-C02", "G5-C03", "G5-C04"],
}


def _assert_no_pass_status(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in {"status", "decision", "result", "execution_status"}:
                assert v != "PASS", f"PASS pre-rellenado prohibido en {path}.{k}"
            _assert_no_pass_status(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_pass_status(item, f"{path}[{idx}]")


def test_audit_m1_gate_templates_strict_contract_and_no_fabricated_pass() -> None:
    templates_dir = AUDIT_M1_DIR / "templates"
    for gate_id, expected_criteria_ids in EXPECTED_GATES.items():
        tpl_path = templates_dir / f"{gate_id}_template.json"
        assert tpl_path.is_file(), f"Falta plantilla {tpl_path}"
        data = json.loads(tpl_path.read_text(encoding="utf-8"))

        assert data["project"] == "Arnes7"
        assert data["milestone"] == "M1"
        assert data["gate_id"] == gate_id
        assert data["contract_version"] == "2.0.0"
        assert data["core_version"] == "7.1.5"
        assert data["status"] == "NOT_EVALUATED"
        assert data["review"] == {
            "decision": "INSUFFICIENT",
            "reviewer_id": None,
            "approval_ref": None,
            "reviewed_utc": None,
        }

        assert isinstance(data["evidence"], list) and len(data["evidence"]) >= 6
        for ev in data["evidence"]:
            assert ev["result"] == "MISSING"
            assert ev["path"] is None
            assert ev["sha256"] is None
            assert ev["baseline_sha"] is None
            assert ev["producer_id"] is None
            assert ev["captured_utc"] is None
            assert ev["command"] is None
            assert ev["exit_code"] is None

        actual_criteria_ids = [c["id"] for c in data["criteria"]]
        assert actual_criteria_ids == expected_criteria_ids
        for crit in data["criteria"]:
            assert crit["expected"] == "PASS with independently verified evidence"
            assert crit["actual"] is None
            assert crit["status"] == "NOT_EVALUATED"
            assert crit["evidence_ids"] == []

        _assert_no_pass_status(data, gate_id)


def test_audit_m1_checklists_and_synthetic_examples() -> None:
    checklist_json_path = AUDIT_M1_DIR / "checklists" / "R0_R9_checklist.json"
    checklist_csv_path = AUDIT_M1_DIR / "checklists" / "R0_R9_checklist.csv"
    assert checklist_json_path.is_file()
    assert checklist_csv_path.is_file()

    checklist = json.loads(checklist_json_path.read_text(encoding="utf-8"))
    assert checklist["project"] == "Arnes7"
    assert checklist["milestone"] == "M1"
    assert checklist["core_version"] == "7.1.5"
    assert checklist["status"] == "NOT_EVALUATED"
    expected_steps = [f"R{i}" for i in range(10)]
    assert [s["step_id"] for s in checklist["steps"]] == expected_steps
    _assert_no_pass_status(checklist, "R0_R9_checklist")

    with checklist_csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["step_id"] for r in rows] == expected_steps
    assert all(r["status"] == "NOT_EVALUATED" for r in rows)

    examples_dir = AUDIT_M1_DIR / "examples"
    for filename in (
        "defect_example.json",
        "correction_example.json",
        "regression_example.json",
    ):
        ex_path = examples_dir / filename
        assert ex_path.is_file(), f"Falta ejemplo {ex_path}"
        ex = json.loads(ex_path.read_text(encoding="utf-8"))
        assert ex.get("synthetic_example") is True
        _assert_no_pass_status(ex, filename)


def test_audit_m1_sha256sums_100_percent_match_and_freeze_r0_outside_audit_dir(
    tmp_path: Path,
) -> None:
    ok, errors = verify_audit_checksums(AUDIT_M1_DIR)
    assert ok is True, f"Errores en audit/m1/SHA256SUMS.json: {errors}"

    # Verificar que freeze-r0 escribe fuera de audit/m1/ sin alterar SHA256SUMS.json
    r0_path = freeze_r0(output_base_dir=tmp_path / "audit_runs")
    assert r0_path.is_file()
    r0_data = json.loads(r0_path.read_text(encoding="utf-8"))
    assert r0_data["core_version"] == "7.1.5"
    assert r0_data["file_count"] > 0
    assert "pyproject.toml" in r0_data["files_sha256"]
    assert "AGENTS.md" in r0_data["files_sha256"]

    ok_after, errors_after = verify_audit_checksums(AUDIT_M1_DIR)
    assert ok_after is True, f"freeze-r0 alteró audit/m1/: {errors_after}"
