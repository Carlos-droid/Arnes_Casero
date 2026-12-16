from __future__ import annotations

import os
import sys

from harness7.crypto import sha256_hex


def raw_bytes_sha256(data: bytes) -> str:
    """Calcula el SHA-256 de bytes crudos sin normalización."""
    return sha256_hex(data)


def ensure_clean_env(
    *,
    phase: str,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construye un entorno mínimo aislado para subprocesos sin heredar secretos."""
    env: dict[str, str] = {
        "HARNESS_PHASE": phase,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C.UTF-8",
    }
    if sys.platform == "win32":
        system_root = os.environ.get("SYSTEMROOT")
        if system_root:
            env["SYSTEMROOT"] = system_root
    if extra_env:
        env.update(extra_env)
    return env
