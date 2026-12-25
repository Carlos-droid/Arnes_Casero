from __future__ import annotations

import json
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness7.crypto import sha256_hex

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = REPO_ROOT / "schemas"
AUDIT_RUNS_DIR = REPO_ROOT / "evals" / "audit_runs"


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _run_capture(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _build_g5_schema_diff(baseline_ref: str) -> dict[str, Any]:
    current_schemas = {
        p.name: sha256_hex(p.read_bytes()) for p in sorted(SCHEMAS_DIR.glob("*.json"))
    }
    rc, out, _ = _run_capture(
        ["git", "ls-tree", "-r", "--name-only", baseline_ref, "schemas"]
    )
    baseline_files = (
        sorted(
            line.strip() for line in out.splitlines() if line.strip().endswith(".json")
        )
        if rc == 0
        else []
    )
    added: list[str] = []
    unchanged: list[str] = []
    modified: list[str] = []
    removed: list[str] = []

    baseline_set = {Path(p).name for p in baseline_files}
    for name, cur_sha in current_schemas.items():
        if name not in baseline_set:
            added.append(name)
            continue
        show_rc, show_out, _ = _run_capture(
            ["git", "show", f"{baseline_ref}:schemas/{name}"]
        )
        if show_rc != 0:
            modified.append(name)
            continue
        base_sha = sha256_hex(show_out.encode("utf-8"))
        # Normalizar CRLF/LF para comparar contenido lógico de esquemas
        base_lf = sha256_hex(show_out.replace("\r\n", "\n").encode("utf-8"))
        cur_lf = sha256_hex(
            (SCHEMAS_DIR / name)
            .read_text(encoding="utf-8")
            .replace("\r\n", "\n")
            .encode("utf-8")
        )
        if cur_sha == base_sha or cur_lf == base_lf:
            unchanged.append(name)
        else:
            modified.append(name)

    for b_name in sorted(baseline_set):
        if b_name not in current_schemas:
            removed.append(b_name)

    return {
        "baseline_ref": baseline_ref,
        "schema_count_current": len(current_schemas),
        "schema_count_baseline": len(baseline_set),
        "added": added,
        "unchanged": unchanged,
        "modified": modified,
        "removed": removed,
        "backward_compatible": (not removed and not modified),
    }


def main() -> int:
    stamp = _utc_stamp()
    out_dir = AUDIT_RUNS_DIR / stamp / "evidence"
    out_dir.mkdir(parents=True, exist_ok=True)

    # G2: platform info + attempts to export locked requirements
    platform_info = {
        "python_version": sys.version,
        "platform": platform.platform(),
        "executable": sys.executable,
        "captured_utc": stamp,
    }
    (out_dir / "python_platform.json").write_text(
        json.dumps(platform_info, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    uv_rc, uv_out, uv_err = _run_capture(
        [
            "uv",
            "export",
            "--format",
            "requirements-txt",
            "--locked",
            "--no-emit-project",
        ]
    )
    if uv_rc == 0 and uv_out.strip():
        lock_path = out_dir / "requirements.lock"
        lock_path.write_text(uv_out, encoding="utf-8")
        g2_status = "EXPORTED_WITH_HASHES"
        g2_lock_sha: str | None = sha256_hex(lock_path.read_bytes())
    else:
        (out_dir / "requirements_export_error.log").write_text(
            (uv_out + "\n" + uv_err).strip() + "\n",
            encoding="utf-8",
        )
        g2_status = "EXPORT_FAILED"
        g2_lock_sha = None

    # G4: execute real adversarial boundaries test suite + JUnit XML
    junit_path = out_dir / "g4_junit.xml"
    g4_rc, g4_out, g4_err = _run_capture(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/security/test_g4_adversarial_boundaries.py",
            "-v",
            f"--junitxml={junit_path}",
        ]
    )
    g4_log = out_dir / "g4_adversarial_log.txt"
    g4_log.write_text((g4_out + "\n" + g4_err).strip() + "\n", encoding="utf-8")

    # G5: schema diff against 75ed903
    g5_diff = _build_g5_schema_diff("75ed903")
    g5_path = out_dir / "g5_schema_diff.json"
    g5_path.write_text(
        json.dumps(g5_diff, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    manifest = {
        "captured_utc": stamp,
        "output_dir": str(out_dir),
        "g2": {
            "status": g2_status,
            "requirements_lock_sha256": g2_lock_sha,
            "exit_code": uv_rc,
        },
        "g4": {
            "status": "PASS_LOCAL" if g4_rc == 0 else "FAIL",
            "exit_code": g4_rc,
            "log_sha256": sha256_hex(g4_log.read_bytes()),
            "junit_exists": junit_path.is_file(),
        },
        "g5": {
            "baseline_ref": "75ed903",
            "backward_compatible": g5_diff["backward_compatible"],
            "added": g5_diff["added"],
            "modified": g5_diff["modified"],
            "removed": g5_diff["removed"],
            "diff_sha256": sha256_hex(g5_path.read_bytes()),
        },
    }
    manifest_path = out_dir / "evidence_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0 if g4_rc == 0 and bool(g5_diff["backward_compatible"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
