from __future__ import annotations

from pathlib import Path

from harness7.agentfixer import FailureDetection
from harness7.learning import LearningRegistry
from plugins.hermes_dory.fixer import (
    HERMES_DORY_FAILURE_CATALOG,
    diagnose_hermes_dory_failures,
)
from plugins.hermes_dory.ontology import load_ontology


def test_fixer_catalog_matches_ontology_exactly() -> None:
    assert set(HERMES_DORY_FAILURE_CATALOG) == load_ontology().all_categories


def test_fixer_diagnose_and_record_incident(tmp_path: Path) -> None:
    ops = tmp_path / "ops"
    registry = LearningRegistry(
        db_path=ops / "learning.sqlite",
        regressions_dir=ops / "regressions",
    )
    det = FailureDetection(
        detector_id="HD-02",
        category="MISSING_PILOT_ITEM",
        severity="MAJOR",
        subject_id="item-3",
        evidence="Falta registro item-3.",
        rule_based=True,
    )
    report = diagnose_hermes_dory_failures(
        run_id="run-hd-fixer-01",
        detections=[det],
        learning_registry=registry,
        criterion_id="HD-02",
    )
    assert len(report.recommendations) == 1
    assert report.recommendations[0].advisory_only is True
    assert report.recommendations[0].target == "ASSEMBLER"
    assert len(report.recorded_incident_ids) == 1

