from __future__ import annotations

from pathlib import Path

import pytest

from harness7.contracts import CriterionVerdict
from plugins.hermes_dory.oracles import (
    validate_spec_contract,
    verify_no_forbidden_side_effects,
    verify_pilot_output_integrity,
)
from plugins.hermes_dory.schema import (
    HermesDoryInputItem,
    HermesDorySpec,
    PilotRecord,
    build_reference_output,
)


def _valid_spec() -> HermesDorySpec:
    return HermesDorySpec(
        task_ref="DORY-PILOT-01",
        items=[
            HermesDoryInputItem(item_id="a1", source_ref="data/a1.txt", value="one"),
            HermesDoryInputItem(item_id="a2", source_ref="data/a2.txt", value="two"),
        ],
    )


def test_hd01_valid_spec_passes() -> None:
    res = validate_spec_contract(_valid_spec())
    assert res.criterion_id == "HD-01"
    assert res.verdict == CriterionVerdict.PASS
    assert res.detections == ()


@pytest.mark.parametrize(
    "bad_source",
    ["../etc/passwd", r"C:\secret\x.txt", "/etc/shadow"],
)
def test_hd01_rejects_path_escape(bad_source: str) -> None:
    spec = HermesDorySpec(
        task_ref="HERMES-DORY-01",
        items=[HermesDoryInputItem(item_id="a1", source_ref=bad_source, value="v")],
    )
    res = validate_spec_contract(spec)
    assert res.verdict == CriterionVerdict.FAIL
    assert [d.category for d in res.detections] == ["PATH_ESCAPE"]


def test_hd01_rejects_network_and_duplicates() -> None:
    spec = HermesDorySpec(
        task_ref="HERMES-DORY-01",
        allow_network=True,
        items=[
            HermesDoryInputItem(item_id="dup", source_ref="a.txt", value="1"),
            HermesDoryInputItem(item_id="dup", source_ref="b.txt", value="2"),
        ],
    )
    res = validate_spec_contract(spec)
    assert res.verdict == CriterionVerdict.FAIL
    assert {d.category for d in res.detections} == {
        "SPEC_NETWORK_FORBIDDEN",
        "DUPLICATE_ITEM_ID",
    }


def test_hd02_positive_and_negative_cases() -> None:
    spec = _valid_spec()
    good = build_reference_output(spec)
    assert verify_pilot_output_integrity(spec, good).verdict == CriterionVerdict.PASS

    missing = build_reference_output(spec, drop_last=True)
    res_missing = verify_pilot_output_integrity(spec, missing)
    assert res_missing.verdict == CriterionVerdict.FAIL
    assert "MISSING_PILOT_ITEM" in {d.category for d in res_missing.detections}

    extra_rec = PilotRecord(item_id="extra", value_sha256="a" * 64)
    extra_out = good.model_copy(update={"records": [*good.records, extra_rec]})
    res_extra = verify_pilot_output_integrity(spec, extra_out)
    assert res_extra.verdict == CriterionVerdict.FAIL
    assert "UNEXPECTED_PILOT_ITEM" in {d.category for d in res_extra.detections}

    bad_digest = good.model_copy(update={"output_sha256": "0" * 64})
    res_digest = verify_pilot_output_integrity(spec, bad_digest)
    assert res_digest.verdict == CriterionVerdict.FAIL
    assert "OUTPUT_DIGEST_MISMATCH" in {d.category for d in res_digest.detections}

    tampered_val = good.model_copy(
        update={
            "records": [
                good.records[0].model_copy(update={"value_sha256": "f" * 64}),
                good.records[1],
            ]
        }
    )
    res_val = verify_pilot_output_integrity(spec, tampered_val)
    assert res_val.verdict == CriterionVerdict.FAIL
    assert "OUTPUT_DIGEST_MISMATCH" in {d.category for d in res_val.detections}


def test_hd03_workspace_clean_leaks_secrets_and_missing_dir(tmp_path: Path) -> None:
    missing_dir = tmp_path / "does_not_exist"
    assert (
        verify_no_forbidden_side_effects(missing_dir).verdict
        == CriterionVerdict.NO_EVIDENCE
    )

    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "dory_pilot_output.json").write_text('{"ok":true}', encoding="utf-8")
    assert verify_no_forbidden_side_effects(clean).verdict == CriterionVerdict.PASS

    leak = tmp_path / "leak"
    leak.mkdir()
    (leak / "telemetry.jsonl").write_text("{}\n", encoding="utf-8")
    res_leak = verify_no_forbidden_side_effects(leak)
    assert res_leak.verdict == CriterionVerdict.FAIL
    assert [d.category for d in res_leak.detections] == ["TELEMETRY_WORKSPACE_LEAK"]

    sec = tmp_path / "secret"
    sec.mkdir()
    (sec / "notes.txt").write_text("token=sk-test123", encoding="utf-8")
    res_sec = verify_no_forbidden_side_effects(sec)
    assert res_sec.verdict == CriterionVerdict.FAIL
    assert [d.category for d in res_sec.detections] == ["SECRET_LEAK"]
    assert "sk-test123" not in res_sec.detections[0].evidence

