from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIT_M1_DIR = REPO_ROOT / "audit" / "m1"
SHA256SUMS_FILE = AUDIT_M1_DIR / "SHA256SUMS.json"
CORE_VERSION = "7.1.5"
CONTRACT_VERSION = "2.0.0"

R0_INVENTORY_PATHS: tuple[str, ...] = (
    "src",
    "schemas",
    "tests",
    "plugins",
    "policy",
    "pyproject.toml",
    "AGENTS.md",
)

IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
        ".venv",
    }
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now_z() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect_audit_m1_checksums(audit_dir: Path = AUDIT_M1_DIR) -> dict[str, str]:
    """
    Calcula SHA-256 de todos los archivos bajo `audit/m1/` (excluyendo
    `SHA256SUMS.json`) usando rutas POSIX relativas ordenadas.
    """
    entries: dict[str, str] = {}
    for file_path in sorted(audit_dir.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(audit_dir).as_posix()
        if rel == "SHA256SUMS.json":
            continue
        entries[rel] = sha256_file(file_path)
    return dict(sorted(entries.items()))


def write_audit_checksums(
    audit_dir: Path = AUDIT_M1_DIR,
) -> Path:
    entries = collect_audit_m1_checksums(audit_dir)
    payload: dict[str, Any] = {
        "project": "Arnes7",
        "milestone": "M1",
        "core_version": CORE_VERSION,
        "contract_version": CONTRACT_VERSION,
        "root": "audit/m1",
        "algorithm": "sha256",
        "files": entries,
    }
    target = audit_dir / "SHA256SUMS.json"
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return target


def verify_audit_checksums(
    audit_dir: Path = AUDIT_M1_DIR,
) -> tuple[bool, list[str]]:
    target = audit_dir / "SHA256SUMS.json"
    if not target.is_file():
        return False, [f"Falta {target}"]
    recorded_raw = json.loads(target.read_text(encoding="utf-8"))
    recorded_files = recorded_raw.get("files")
    if not isinstance(recorded_files, dict):
        return False, ["SHA256SUMS.json no contiene el objeto 'files'"]

    actual_files = collect_audit_m1_checksums(audit_dir)
    errors: list[str] = []

    recorded_keys = sorted(str(k) for k in recorded_files)
    actual_keys = sorted(actual_files.keys())
    if recorded_keys != actual_keys:
        missing = sorted(set(recorded_keys) - set(actual_keys))
        extra = sorted(set(actual_keys) - set(recorded_keys))
        if missing:
            errors.append(f"Archivos ausentes respecto a SHA256SUMS.json: {missing}")
        if extra:
            errors.append(f"Archivos no inventariados en SHA256SUMS.json: {extra}")

    for rel in sorted(set(recorded_keys) & set(actual_keys)):
        expected_sha = str(recorded_files[rel])
        actual_sha = actual_files[rel]
        if expected_sha != actual_sha:
            errors.append(
                f"Hash divergente en {rel}: "
                f"esperado={expected_sha}, actual={actual_sha}"
            )
    return len(errors) == 0, errors


def _git_head_sha(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN"


def _collect_r0_inventory(repo_root: Path) -> dict[str, str]:
    inventory: dict[str, str] = {}
    for rel_root in R0_INVENTORY_PATHS:
        target = repo_root / rel_root
        if not target.exists():
            continue
        if target.is_file():
            inventory[target.relative_to(repo_root).as_posix()] = sha256_file(target)
        elif target.is_dir():
            for p in sorted(target.rglob("*")):
                if not p.is_file():
                    continue
                if any(part in IGNORED_DIR_NAMES for part in p.parts):
                    continue
                if p.suffix == ".pyc":
                    continue
                inventory[p.relative_to(repo_root).as_posix()] = sha256_file(p)
    return dict(sorted(inventory.items()))


def freeze_r0(
    *,
    repo_root: Path = REPO_ROOT,
    output_base_dir: Path | None = None,
) -> Path:
    """
    Genera `evals/audit_runs/<timestamp>/R0_baseline.json` (fuera de `audit/m1/`)
    con `commit_sha`, `core_version`, fecha UTC e inventario SHA-256 del repositorio.
    """
    base = output_base_dir or (repo_root / "evals" / "audit_runs")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = base / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    out_file = run_dir / "R0_baseline.json"

    inventory = _collect_r0_inventory(repo_root)
    payload: dict[str, Any] = {
        "project": "Arnes7",
        "milestone": "M1",
        "step_id": "R0",
        "core_version": CORE_VERSION,
        "contract_version": CONTRACT_VERSION,
        "commit_sha": _git_head_sha(repo_root),
        "captured_utc": utc_now_z(),
        "included_roots": list(R0_INVENTORY_PATHS),
        "file_count": len(inventory),
        "files_sha256": inventory,
    }
    out_file.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return out_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Herramientas deterministas del paquete de auditoría M1"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sum = sub.add_parser(
        "checksums",
        help="Genera o verifica audit/m1/SHA256SUMS.json",
    )
    p_sum.add_argument(
        "--verify",
        action="store_true",
        help="Verifica audit/m1/SHA256SUMS.json sin sobrescribirlo",
    )
    p_sum.add_argument(
        "--audit-dir",
        type=Path,
        default=AUDIT_M1_DIR,
        help="Directorio raíz del paquete audit/m1",
    )

    p_r0 = sub.add_parser(
        "freeze-r0",
        help="Genera R0_baseline.json en evals/audit_runs/<timestamp>/",
    )
    p_r0.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directorio base de salida (por defecto evals/audit_runs)",
    )

    args = parser.parse_args(argv)
    if args.command == "checksums":
        if args.verify:
            ok, errors = verify_audit_checksums(args.audit_dir)
            if ok:
                print("OK: audit/m1/SHA256SUMS.json verificado al 100 %.")
                return 0
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
        target = write_audit_checksums(args.audit_dir)
        print(f"Generado: {target}")
        return 0

    if args.command == "freeze-r0":
        out = freeze_r0(repo_root=REPO_ROOT, output_base_dir=args.output_dir)
        print(f"Baseline R0 congelado en: {out}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
