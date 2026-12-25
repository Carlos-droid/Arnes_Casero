from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry

from harness7.contracts import FrontierPackage, TaskSpec, VisualObservation
from harness7.crypto import sha256_hex
from harness7.frontier import (
    FrontierValidationError,
    validate_frontier_package_bytes,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIT_M1_DIR = REPO_ROOT / "audit" / "m1"
AUDIT_RUNS_DIR = REPO_ROOT / "evals" / "audit_runs"


def _utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _run(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _head_sha() -> str:
    rc, out, _ = _run(["git", "rev-parse", "HEAD"])
    return out.strip() if rc == 0 and out.strip() else "UNKNOWN"


def _load_schema_at_ref(ref: str, schema_name: str) -> dict[str, Any]:
    rc, out, err = _run(["git", "show", f"{ref}:schemas/{schema_name}"])
    if rc != 0:
        raise RuntimeError(f"No se pudo leer {ref}:schemas/{schema_name}: {err}")
    loaded: dict[str, Any] = json.loads(out)
    return loaded


def _run_g5_legacy_and_rollback_checks(
    out_dir: Path,
    baseline_ref: str,
) -> tuple[dict[str, Any], Path]:
    # 1. Fixture legacy TaskSpec 1.0.0
    legacy_task = {
        "schema_version": "1.0.0",
        "campaign_id": "camp-legacy",
        "run_id": "run-legacy-01",
        "task_id": "task-legacy-01",
        "trace_id": "trace-legacy-01",
        "application_id": "app-core",
        "profile_id": "files-json",
        "environment": "ci-local",
        "data_class": "internal",
        "mode": "SCRIPTED",
        "target_resource": "config.json",
        "payload": {"k": "v"},
    }
    TaskSpec.model_validate(legacy_task)
    old_task_schema = _load_schema_at_ref(baseline_ref, "taskspec-1.0.0.schema.json")
    Draft202012Validator(old_task_schema, registry=Registry()).validate(legacy_task)

    # 2. Fixtures legacy VisualObservation (canvas2d y threejs siguen válidos)
    legacy_vis_results: dict[str, bool] = {}
    old_vis_schema = _load_schema_at_ref(
        baseline_ref, "visualobservation-1.0.0.schema.json"
    )
    vis_validator = Draft202012Validator(old_vis_schema, registry=Registry())
    for renderer in ("canvas2d", "threejs"):
        obs = {
            "schema_version": "1.0.0",
            "observation_id": f"obs-{renderer}",
            "run_id": "run-legacy-01",
            "attempt_id": 1,
            "candidate_seq": 1,
            "renderer": renderer,
            "viewport_width": 1280,
            "viewport_height": 720,
            "console_errors": [],
            "csp_violations": [],
            "controls_verified": ["play", "pause", "reset"],
            "state_progression_verified": True,
            "screenshot_path": "shot.png",
            "screenshot_sha256": "a" * 64,
            "observed_at": "2026-12-25T00:00:00Z",
            "signature_hex": "b" * 128,
        }
        VisualObservation.model_validate(obs)
        vis_validator.validate(obs)
        legacy_vis_results[renderer] = True

    # 3. Rechazo de versión desconocida sin coerción silenciosa (G5-C02)
    unknown_ver_rejected = False
    bad_pkg = {
        "schema_version": "9.9.9",
        "package_id": "pkg-bad-ver",
        "goal": "reject unknown version",
        "constraints": [],
        "acceptance_criteria": ["E2E-01"],
        "provenance": {
            "producer_id": "g5-check",
            "model_name": "deterministic",
            "created_at": "2026-12-25T00:00:00Z",
        },
        "task_spec": legacy_task,
    }
    try:
        validate_frontier_package_bytes(json.dumps(bad_pkg).encode("utf-8"))
    except FrontierValidationError:
        unknown_ver_rejected = True

    # 4. Rollback lógico: quitar FrontierPackage deja TaskSpec legacy 100% operativo
    cur_task_schema = json.loads(
        (REPO_ROOT / "schemas" / "taskspec-1.0.0.schema.json").read_text(
            encoding="utf-8"
        )
    )
    rollback_task_schema_identical = old_task_schema == cur_task_schema

    # 5. Validar FrontierPackage actual también envuelve TaskSpec sin alterarlo
    good_pkg = {**bad_pkg, "schema_version": "1.0.0", "package_id": "pkg-good"}
    pkg_model = FrontierPackage.model_validate(good_pkg)
    envelope_preserves_task = (
        pkg_model.task_spec.model_dump()
        == TaskSpec.model_validate(legacy_task).model_dump()
    )

    result = {
        "baseline_ref": baseline_ref,
        "legacy_taskspec_valid_on_old_and_new": True,
        "legacy_visual_observation_renderers": legacy_vis_results,
        "unknown_schema_version_rejected": unknown_ver_rejected,
        "rollback_taskspec_schema_identical": rollback_task_schema_identical,
        "frontier_envelope_preserves_taskspec": envelope_preserves_task,
        "all_checks_passed": (
            all(legacy_vis_results.values())
            and unknown_ver_rejected
            and rollback_task_schema_identical
            and envelope_preserves_task
        ),
    }
    out_path = out_dir / "g5_compat_and_rollback.json"
    out_path.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result, out_path


def main() -> int:
    head = _head_sha()
    captured = _utc_iso()
    stamp = _utc_stamp()
    out_dir = AUDIT_RUNS_DIR / stamp / "m1_draft"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Ejecutar G4 real
    g4_junit = out_dir / "g4_junit.xml"
    g4_cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/security/test_g4_adversarial_boundaries.py",
        "-v",
        f"--junitxml={g4_junit}",
    ]
    g4_rc, g4_out, g4_err = _run(g4_cmd)
    g4_log = out_dir / "g4_adversarial_log.txt"
    g4_log.write_text((g4_out + "\n" + g4_err).strip() + "\n", encoding="utf-8")

    # Ejecutar G5 compatibilidad legacy + rollback vs 75ed903
    g5_res, g5_compat_path = _run_g5_legacy_and_rollback_checks(out_dir, "75ed903")

    # Construir borrador G4 (sin fabricar aprobación independiente)
    g4_tpl = json.loads(
        (AUDIT_M1_DIR / "templates" / "G4_template.json").read_text(encoding="utf-8")
    )
    g4_tpl["status"] = "DRAFT_LOCAL_PASS" if g4_rc == 0 else "FAIL"
    g4_tpl["baseline_sha"] = head
    for ev in g4_tpl["evidence"]:
        if ev["id"] in {"G4-E02", "G4-E03", "G4-E04", "G4-E05", "G4-E06"}:
            ev["result"] = "CAPTURED_LOCAL" if g4_rc == 0 else "FAIL"
            ev["path"] = str(g4_log.relative_to(REPO_ROOT)).replace("\\", "/")
            ev["sha256"] = sha256_hex(g4_log.read_bytes())
            ev["baseline_sha"] = head
            ev["producer_id"] = "local-prepare-g4-g5"
            ev["captured_utc"] = captured
            ev["command"] = " ".join(g4_cmd)
            ev["exit_code"] = g4_rc
    g4_draft_path = out_dir / "G4_evidence_draft.json"
    g4_draft_path.write_text(
        json.dumps(g4_tpl, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Construir borrador G5 (sin fabricar aprobación independiente)
    g5_tpl = json.loads(
        (AUDIT_M1_DIR / "templates" / "G5_template.json").read_text(encoding="utf-8")
    )
    g5_ok = bool(g5_res["all_checks_passed"])
    g5_tpl["status"] = "DRAFT_LOCAL_PASS" if g5_ok else "FAIL"
    g5_tpl["baseline_sha"] = head
    for ev in g5_tpl["evidence"]:
        if ev["id"] in {"G5-E05", "G5-E06", "G5-E07"}:
            ev["result"] = "CAPTURED_LOCAL" if g5_ok else "FAIL"
            ev["path"] = str(g5_compat_path.relative_to(REPO_ROOT)).replace("\\", "/")
            ev["sha256"] = sha256_hex(g5_compat_path.read_bytes())
            ev["baseline_sha"] = head
            ev["producer_id"] = "local-prepare-g4-g5"
            ev["captured_utc"] = captured
            ev["command"] = "python scripts/prepare_g4_g5_records.py"
            ev["exit_code"] = 0 if g5_ok else 1
    g5_draft_path = out_dir / "G5_evidence_draft.json"
    g5_draft_path.write_text(
        json.dumps(g5_tpl, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    summary = {
        "baseline_sha": head,
        "captured_utc": captured,
        "output_dir": str(out_dir),
        "g4_exit_code": g4_rc,
        "g4_draft": str(g4_draft_path),
        "g5_all_checks_passed": g5_ok,
        "g5_draft": str(g5_draft_path),
        "review_decision": "INSUFFICIENT",
        "note": (
            "Borradores locales generados fuera de audit/m1/. "
            "No sustituyen la revisión independiente R1/R8 ni alteran SHA256SUMS.json."
        ),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if (g4_rc == 0 and g5_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
