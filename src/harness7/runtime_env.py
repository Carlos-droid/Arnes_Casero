from __future__ import annotations

import os
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Literal

from harness7.contracts import StrictModel

RuntimeModeArg = Literal["auto", "antigravity", "api"]

_ANTIGRAVITY_ENV_KEYS: tuple[str, ...] = (
    "ANTIGRAVITY_SESSION",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_APP_DATA",
    "AGY_ACCOUNT",
    "AGY_RUNTIME",
    "GEMINI_ANTIGRAVITY_MODE",
)

_EXTERNAL_API_ENV_KEYS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
)


class RuntimeHost(StrEnum):
    """Entorno de ejecución detectado para Arnés 7.1.5."""

    ANTIGRAVITY_HOST = "ANTIGRAVITY_HOST"
    STANDALONE_API = "STANDALONE_API"


class RuntimeDetectionResult(StrictModel):
    """Resultado determinista de detección de entorno sin exponer secretos."""

    host: RuntimeHost
    mode_requested: RuntimeModeArg
    skip_direct_api: bool
    has_external_api_key: bool
    detected_signals: tuple[str, ...]


def detect_runtime_environment(
    *,
    mode: RuntimeModeArg = "auto",
    environ: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> RuntimeDetectionResult:
    """
    Detecta si el arnés corre dentro de Antigravity (con o sin API externa).

    - En modo `ANTIGRAVITY_HOST`, se ejecuta el arnés completo (PLAN, PolicyEngine,
      VERIFY T08, LearningRegistry/AgentFixer y PromotionGate) pero se omite el
      despacho de API LLM externa (`skip_direct_api=True`), delegando la generación
      al host Antigravity.
    - Nunca lee ni registra el valor de claves privadas o API keys; solo verifica
      presencia booleana.
    """
    env = os.environ if environ is None else environ
    work_cwd = Path.cwd() if cwd is None else cwd
    has_api_key = any(bool(env.get(k, "").strip()) for k in _EXTERNAL_API_ENV_KEYS)

    if mode == "antigravity":
        return RuntimeDetectionResult(
            host=RuntimeHost.ANTIGRAVITY_HOST,
            mode_requested=mode,
            skip_direct_api=True,
            has_external_api_key=has_api_key,
            detected_signals=("override:antigravity",),
        )

    if mode == "api":
        return RuntimeDetectionResult(
            host=RuntimeHost.STANDALONE_API,
            mode_requested=mode,
            skip_direct_api=False,
            has_external_api_key=has_api_key,
            detected_signals=("override:api",),
        )

    signals: list[str] = []
    for key in _ANTIGRAVITY_ENV_KEYS:
        if env.get(key, "").strip():
            signals.append(f"env:{key}")

    cwd_norm = str(work_cwd).replace("\\", "/").lower()
    if "/.gemini/antigravity" in cwd_norm:
        signals.append("cwd:.gemini/antigravity")

    if signals:
        return RuntimeDetectionResult(
            host=RuntimeHost.ANTIGRAVITY_HOST,
            mode_requested=mode,
            skip_direct_api=True,
            has_external_api_key=has_api_key,
            detected_signals=tuple(signals),
        )

    return RuntimeDetectionResult(
        host=RuntimeHost.STANDALONE_API,
        mode_requested=mode,
        skip_direct_api=False,
        has_external_api_key=has_api_key,
        detected_signals=("default:standalone_api",),
    )
