from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from harness7.contracts import DataClass

_HTML_FENCE_RE = re.compile(r"```(?:html)?\s*([\s\S]*?)```", re.IGNORECASE)
_REMOTE_ALLOWED_DATA_CLASSES = frozenset({DataClass.PUBLIC, DataClass.INTERNAL})


class RemoteLLMError(RuntimeError):
    """Error de política o transporte en inferencia LIVE_REMOTE."""


@dataclass(frozen=True)
class RemoteLLMConfig:
    model: str
    api_base: str = "https://api.deepseek.com/v1"
    api_key_env: str = "DEEPSEEK_API_KEY"
    timeout_seconds: float = 120.0
    max_tokens: int = 8192
    temperature: float = 0.0


@dataclass(frozen=True)
class RemoteLLMResponse:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int


def extract_html_document(text: str) -> str:
    """Extrae un documento HTML completo y rechaza respuestas truncadas sin </html>."""
    match = _HTML_FENCE_RE.search(text)
    candidate = match.group(1).strip() if match else text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```[a-zA-Z]*\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate).strip()
    lower = candidate.lower()
    if "<html" not in lower and "<!doctype html" not in lower:
        raise RemoteLLMError("La respuesta LLM no contiene un documento HTML válido")
    if "</html>" not in lower:
        raise RemoteLLMError("Documento HTML truncado: falta cierre </html>")
    return candidate


class OpenAICompatibleClient:
    """Cliente LIVE_REMOTE OpenAI-compatible (DeepSeek) usando solo stdlib."""

    def __init__(self, config: RemoteLLMConfig) -> None:
        self._cfg = config

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        data_class: DataClass,
        max_tokens: int | None = None,
    ) -> RemoteLLMResponse:
        if data_class not in _REMOTE_ALLOWED_DATA_CLASSES:
            raise RemoteLLMError(
                f"DataClass {data_class.value!r} prohibido en LIVE_REMOTE"
            )
        api_key = os.environ.get(self._cfg.api_key_env, "").strip()
        if not api_key:
            raise RemoteLLMError(
                f"Variable de entorno {self._cfg.api_key_env!r} no configurada"
            )

        url = self._cfg.api_base.rstrip("/") + "/chat/completions"
        model_name = (
            self._cfg.model.split("/", 1)[1]
            if "/" in self._cfg.model
            else self._cfg.model
        )
        body: dict[str, Any] = {
            "model": model_name,
            "temperature": self._cfg.temperature,
            "max_tokens": max_tokens or self._cfg.max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            if url.startswith(("http://127.0.0.1", "http://localhost")):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=self._cfg.timeout_seconds) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
            else:
                with urllib.request.urlopen(
                    req, timeout=self._cfg.timeout_seconds
                ) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RemoteLLMError(f"Error llamando a {url}: {exc}") from exc

        choices = raw.get("choices") or []
        if not choices:
            raise RemoteLLMError("Respuesta sin choices desde endpoint LLM")
        content = str(choices[0]["message"]["content"])
        usage = raw.get("usage") or {}
        return RemoteLLMResponse(
            content=content,
            model=str(raw.get("model", model_name)),
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
        )
