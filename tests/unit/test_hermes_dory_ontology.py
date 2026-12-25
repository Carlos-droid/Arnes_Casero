from __future__ import annotations

from plugins.hermes_dory.ontology import load_ontology


def test_ontology_closed_vocabulary_and_disjoint_categories() -> None:
    ont = load_ontology()
    assert len(ont.all_categories) == 8

    seen: set[str] = set()
    for cid, cats in ont.criteria.items():
        for cat in cats:
            assert cat not in seen, f"Categoría duplicada {cat} en {cid}"
            seen.add(cat)

    assert len(ont.telemetry_events) == 6
    assert all(ev.startswith("PILOT_") for ev in ont.telemetry_events)
    assert ont.task_refs == ("HERMES-DORY-01", "DORY-PILOT-01")

