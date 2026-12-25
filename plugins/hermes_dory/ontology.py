from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ONTOLOGY_PATH = Path(__file__).resolve().parent / "ontology.json"


@dataclass(frozen=True)
class HermesDoryOntology:
    task_refs: tuple[str, ...]
    criteria: dict[str, tuple[str, ...]]
    criterion_phase: dict[str, str]
    criterion_oracle: dict[str, str]
    telemetry_events: dict[str, tuple[str, ...]]
    secret_patterns: tuple[str, ...]
    forbidden_workspace_files: tuple[str, ...]

    @property
    def all_categories(self) -> frozenset[str]:
        cats: set[str] = set()
        for items in self.criteria.values():
            cats.update(items)
        return frozenset(cats)


def load_ontology(path: Path = ONTOLOGY_PATH) -> HermesDoryOntology:
    raw = json.loads(path.read_text(encoding="utf-8"))
    criteria: dict[str, tuple[str, ...]] = {}
    criterion_phase: dict[str, str] = {}
    criterion_oracle: dict[str, str] = {}
    for cid, spec in raw["criteria"].items():
        criteria[str(cid)] = tuple(str(c) for c in spec["categories"])
        criterion_phase[str(cid)] = str(spec["phase"])
        criterion_oracle[str(cid)] = str(spec["oracle"])

    telemetry_events: dict[str, tuple[str, ...]] = {
        str(ev): tuple(str(k) for k in keys)
        for ev, keys in raw["telemetry_events"].items()
    }
    return HermesDoryOntology(
        task_refs=tuple(str(t) for t in raw["task_refs"]),
        criteria=criteria,
        criterion_phase=criterion_phase,
        criterion_oracle=criterion_oracle,
        telemetry_events=telemetry_events,
        secret_patterns=tuple(str(p) for p in raw["secret_patterns"]),
        forbidden_workspace_files=tuple(
            str(f) for f in raw["forbidden_workspace_files"]
        ),
    )

