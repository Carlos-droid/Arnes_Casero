from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from harness7.canonical.file_bytes import ensure_clean_env
from harness7.contracts import ExecutorLedger, LedgerEntry
from harness7.crypto import (
    canonical_json_bytes,
    sha256_hex,
    sign_attestation,
    strict_json_loads,
    utc_now_z,
)


@dataclass(frozen=True)
class WorkerInvocationResult:
    call_id: str
    outcome: Literal["OK", "ERROR", "TIMEOUT", "KILLED"]
    output: dict[str, Any]
    stderr_excerpt: str
    dispatched_at: str
    completed_at: str


class SupervisorError(RuntimeError):
    """Error operativo en el supervisor de ejecución."""


class ExecutionSupervisor:
    """
    Proceso confiable fuera del sandbox.
    Lanza el worker efímero sin red ni claves, aplica timeouts con SIGKILL al grupo
    de procesos y firma el ExecutorLedger con su clave Ed25519 exclusiva.
    """

    def __init__(
        self,
        *,
        supervisor_id: str,
        run_id: str,
        attempt_id: int,
        private_key_hex: str,
        require_network_namespace: bool = True,
    ) -> None:
        self._supervisor_id = supervisor_id
        self._run_id = run_id
        self._attempt_id = attempt_id
        self._private_key_hex = private_key_hex
        self._require_netns = require_network_namespace
        self._window_opened_at = utc_now_z()
        self._window_closed_at: str | None = None
        self._sealed = False
        self._entries: list[LedgerEntry] = []

    @property
    def is_sealed(self) -> bool:
        return self._sealed

    def _build_worker_command(self) -> list[str]:
        base_cmd = [sys.executable, "-m", "harness7.worker"]
        if not self._require_netns:
            return base_cmd
        unshare_bin = shutil.which("unshare")
        if unshare_bin is None:
            raise SupervisorError(
                "unshare no disponible y require_network_namespace=True; "
                "abortando sin degradar"
            )
        return [unshare_bin, "--net", "--map-root-user", *base_cmd]

    def dispatch(
        self,
        *,
        call_id: str,
        phase: str,
        tool_name: str,
        tool_version: str,
        arguments: dict[str, Any],
        timeout_seconds: float,
    ) -> WorkerInvocationResult:
        if self._sealed:
            raise SupervisorError("No se puede despachar tras sellar el ExecutorLedger")

        request_payload = {
            "call_id": call_id,
            "phase": phase,
            "tool_name": tool_name,
            "tool_version": tool_version,
            "arguments": arguments,
        }
        req_bytes = canonical_json_bytes(request_payload)
        req_sha = sha256_hex(req_bytes)

        cmd = self._build_worker_command()
        clean_env = ensure_clean_env(phase=phase)
        # Asegurar PYTHONPATH mínimo para localizar el paquete sin heredar entorno
        src_root = str(Path(__file__).resolve().parents[1])
        clean_env["PYTHONPATH"] = src_root

        dispatched_at = utc_now_z()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=clean_env,
            start_new_session=True,
        )

        outcome: Literal["OK", "ERROR", "TIMEOUT", "KILLED"] = "ERROR"
        parsed_out: dict[str, Any] = {}
        stderr_text = ""

        try:
            stdout_raw, stderr_raw = proc.communicate(
                input=req_bytes, timeout=timeout_seconds
            )
            stderr_text = stderr_raw.decode("utf-8", errors="replace")[:1024]
            if proc.returncode == 0:
                loaded = strict_json_loads(stdout_raw)
                if isinstance(loaded, dict):
                    parsed_out = loaded
                    outcome = "OK" if loaded.get("ok") is True else "ERROR"
                else:
                    outcome = "ERROR"
                    parsed_out = {"ok": False, "error": "INVALID_WORKER_STDOUT"}
            elif proc.returncode < 0:
                outcome = "KILLED"
                parsed_out = {"ok": False, "signal": -proc.returncode}
            else:
                outcome = "ERROR"
                parsed_out = {"ok": False, "returncode": proc.returncode}
        except subprocess.TimeoutExpired:
            outcome = "TIMEOUT"
            if sys.platform != "win32":
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            _, stderr_raw = proc.communicate()
            stderr_text = stderr_raw.decode("utf-8", errors="replace")[:1024]
            parsed_out = {"ok": False, "error": "TIMEOUT_KILLED"}
        except Exception as exc:
            outcome = "ERROR"
            parsed_out = {"ok": False, "error": str(exc)}

        completed_at = utc_now_z()
        entry = LedgerEntry(
            seq=len(self._entries) + 1,
            call_id=call_id,
            request_sha256=req_sha,
            dispatched_at=dispatched_at,
            completed_at=completed_at,
            outcome=outcome,
        )
        self._entries.append(entry)

        return WorkerInvocationResult(
            call_id=call_id,
            outcome=outcome,
            output=parsed_out,
            stderr_excerpt=stderr_text,
            dispatched_at=dispatched_at,
            completed_at=completed_at,
        )

    def seal_and_sign(self) -> ExecutorLedger:
        if not self._sealed:
            self._window_closed_at = utc_now_z()
            self._sealed = True
        return self.snapshot_signed()

    def snapshot_signed(self) -> ExecutorLedger:
        payload_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "ledger_id": f"led-{uuid.uuid4()}",
            "run_id": self._run_id,
            "attempt_id": self._attempt_id,
            "supervisor_id": self._supervisor_id,
            "window_opened_at": self._window_opened_at,
            "window_closed_at": self._window_closed_at,
            "sealed": self._sealed,
            "dispatch_count": len(self._entries),
            "entries": [json.loads(e.model_dump_json()) for e in self._entries],
        }
        sig_hex = sign_attestation(payload_without_sig, self._private_key_hex)
        return ExecutorLedger.model_validate(
            {**payload_without_sig, "signature_hex": sig_hex}
        )
