from __future__ import annotations

import json
import random
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness7.crypto import sha256_hex  # noqa: E402
from plugins.hermes_dory.runner import run_dory_pilot  # noqa: E402
from plugins.hermes_dory.schema import (  # noqa: E402
    DoryPilotOutput,
    HermesDoryInputItem,
    HermesDorySpec,
)

MANIFEST_PATH = REPO_ROOT / "plugins" / "hermes_dory" / "manifest.json"
AUDIT_RUNS_DIR = REPO_ROOT / "evals" / "audit_runs"


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _git_head() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "UNKNOWN"


def _deterministic_items(
    count: int = 50, seed: int = 1337
) -> list[HermesDoryInputItem]:
    rng = random.Random(seed)
    return [
        HermesDoryInputItem(
            item_id=f"item-{i:03d}",
            source_ref=f"batch/file_{i:03d}.txt",
            value=f"val-{i:03d}-{rng.randint(100000, 999999)}",
        )
        for i in range(1, count + 1)
    ]


def main() -> int:
    stamp = _utc_stamp()
    base_dir = AUDIT_RUNS_DIR / stamp / "hermes_dory"
    base_dir.mkdir(parents=True, exist_ok=True)

    manifest_sha = sha256_hex(MANIFEST_PATH.read_bytes())
    items_50 = _deterministic_items(count=50, seed=1337)
    spec_50 = HermesDorySpec(task_ref="DORY-PILOT-01", items=items_50)

    scenarios: dict[str, dict[str, Any]] = {}

    t0 = time.monotonic()
    r1 = run_dory_pilot(
        spec_50,
        run_id="e-hd-1",
        trace_id="tr-e-hd-1",
        work_dir=base_dir / "e_hd_1_work",
        telemetry_dir=base_dir / "e_hd_1_tel",
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=manifest_sha,
    )
    out1_sha = (
        DoryPilotOutput.model_validate_json(
            r1.output_path.read_text(encoding="utf-8")
        ).output_sha256
        if r1.output_path is not None
        else None
    )
    scenarios["E-HD-1"] = {
        "pass": r1.passed and r1.attempts == 1 and r1.verify_returns == 0,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 3),
        "metrics": {
            "attempts": r1.attempts,
            "verify_returns": r1.verify_returns,
            "output_sha256": out1_sha,
        },
    }

    t1 = time.monotonic()
    r2 = run_dory_pilot(
        spec_50,
        run_id="e-hd-2",
        trace_id="tr-e-hd-2",
        work_dir=base_dir / "e_hd_2_work",
        telemetry_dir=base_dir / "e_hd_2_tel",
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=manifest_sha,
        inject_first_attempt_fault=True,
    )
    scenarios["E-HD-2"] = {
        "pass": r2.passed and r2.attempts == 2 and r2.verify_returns == 1,
        "elapsed_ms": round((time.monotonic() - t1) * 1000.0, 3),
        "metrics": {
            "attempts": r2.attempts,
            "verify_returns": r2.verify_returns,
            "fixer_reports": len(r2.fixer_reports),
        },
    }

    t2 = time.monotonic()
    adv_spec = HermesDorySpec(
        task_ref="HERMES-DORY-01",
        allow_network=True,
        items=[HermesDoryInputItem(item_id="bad-1", source_ref="../x", value="v")],
    )
    e3_work = base_dir / "e_hd_3_work"
    r3 = run_dory_pilot(
        adv_spec,
        run_id="e-hd-3",
        trace_id="tr-e-hd-3",
        work_dir=e3_work,
        telemetry_dir=base_dir / "e_hd_3_tel",
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=manifest_sha,
    )
    e3_events = [
        json.loads(ln)
        for ln in r3.telemetry.jsonl_path.read_text(encoding="utf-8").splitlines()
    ]
    e3_cats = sorted(e3_events[-1]["details"]["categories"]) if e3_events else []
    scenarios["E-HD-3"] = {
        "pass": (
            (not r3.passed)
            and (not e3_work.exists())
            and e3_cats == ["PATH_ESCAPE", "SPEC_NETWORK_FORBIDDEN"]
        ),
        "elapsed_ms": round((time.monotonic() - t2) * 1000.0, 3),
        "metrics": {
            "work_dir_exists": e3_work.exists(),
            "categories": e3_cats,
        },
    }

    t3 = time.monotonic()
    r4 = run_dory_pilot(
        spec_50,
        run_id="e-hd-4",
        trace_id="tr-e-hd-4",
        work_dir=base_dir / "e_hd_4_work",
        telemetry_dir=base_dir / "e_hd_4_tel",
        manifest_path=MANIFEST_PATH,
        pinned_manifest_sha256=manifest_sha,
    )
    out4_sha = (
        DoryPilotOutput.model_validate_json(
            r4.output_path.read_text(encoding="utf-8")
        ).output_sha256
        if r4.output_path is not None
        else None
    )
    scenarios["E-HD-4"] = {
        "pass": bool(out1_sha) and out1_sha == out4_sha,
        "elapsed_ms": round((time.monotonic() - t3) * 1000.0, 3),
        "metrics": {
            "run1_output_sha256": out1_sha,
            "run2_output_sha256": out4_sha,
            "identical": out1_sha == out4_sha,
        },
    }

    all_pass = all(bool(s["pass"]) for s in scenarios.values())
    report = {
        "captured_utc": stamp,
        "git_commit": _git_head(),
        "manifest_sha256": manifest_sha,
        "acceptance_level": "advisory_structural",
        "all_pass": all_pass,
        "scenarios": scenarios,
    }
    report_path = base_dir / "empirical_report.json"
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
