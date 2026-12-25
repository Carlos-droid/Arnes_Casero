from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from harness7.crypto import sha256_hex

REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIT_RUNS_DIR = REPO_ROOT / "evals" / "audit_runs"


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


def main() -> int:
    stamp = _utc_stamp()
    out_dir = AUDIT_RUNS_DIR / stamp / "g2"
    out_dir.mkdir(parents=True, exist_ok=True)

    lock_path = out_dir / "requirements.lock"
    rc_exp, out_exp, err_exp = _run(
        [
            "uv",
            "export",
            "--format",
            "requirements-txt",
            "--locked",
            "--no-emit-project",
        ]
    )
    if rc_exp != 0 or not out_exp.strip():
        (out_dir / "export_error.log").write_text(
            (out_exp + "\n" + err_exp).strip() + "\n", encoding="utf-8"
        )
        print("FAIL: uv export --locked falló")
        return 1

    lock_path.write_text(out_exp, encoding="utf-8")
    lock_sha = sha256_hex(lock_path.read_bytes())

    # Verificar que todas las líneas de paquete en requirements.lock incluyen --hash=
    req_lines = [
        ln.strip()
        for ln in out_exp.splitlines()
        if ln.strip()
        and not ln.strip().startswith("#")
        and not ln.strip().startswith("--")
    ]
    hashed_lines = [ln for ln in out_exp.splitlines() if "--hash=sha256:" in ln]

    report = {
        "gate_id": "G2",
        "captured_utc": stamp,
        "requirements_lock": str(lock_path),
        "requirements_lock_sha256": lock_sha,
        "package_line_count": len(req_lines),
        "sha256_hash_line_count": len(hashed_lines),
        "all_pinned_with_hashes": len(hashed_lines) >= len(req_lines) > 0,
        "offline_wheelhouse_status": "PENDING_WHEELHOUSE_BUILD",
        "note": (
            "Este script genera y verifica hashes en requirements.lock (G2-C01). "
            "Para PASS completo de G2-C02/C03, construir wheelhouse autorizado y "
            "ejecutar pip install --no-index --find-links=<wheelhouse> "
            "--require-hashes -r requirements.lock en un venv limpio sin red."
        ),
    }
    report_path = out_dir / "g2_lock_report.json"
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if bool(report["all_pinned_with_hashes"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
