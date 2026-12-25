from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness7.crypto import canonical_json_bytes, sha256_hex, utc_now_z


class TelemetryError(ValueError):
    """Error de configuración o invariante de observabilidad."""


@dataclass(frozen=True)
class TelemetrySummary:
    jsonl_path: Path
    summary_path: Path
    telemetry_sha256: str
    total_events: int


class TelemetryEmitter:
    """
    Emisor append-only de telemetría estructurada (JSONL + run_summary.json).
    Regla 4: estrictamente advisory_only (sin autoridad de decisión).
    Regla 7: prohibido escribir dentro del espacio editable del workspace.
    """

    def __init__(
        self,
        *,
        output_dir: Path,
        editable_workspace: Path,
        trace_id: str,
        run_id: str,
    ) -> None:
        out_resolved = output_dir.resolve()
        work_resolved = editable_workspace.resolve()
        if out_resolved == work_resolved or work_resolved in out_resolved.parents:
            raise TelemetryError(
                "Regla 7: telemetry output_dir no puede ubicarse dentro "
                "del espacio editable"
            )
        out_resolved.mkdir(parents=True, exist_ok=True)
        self._output_dir = out_resolved
        self._jsonl_path = out_resolved / "telemetry.jsonl"
        self._summary_path = out_resolved / "run_summary.json"
        self._trace_id = trace_id
        self._run_id = run_id
        self._seq = 0
        self._started_monotonic = time.monotonic()

    @property
    def jsonl_path(self) -> Path:
        return self._jsonl_path

    @property
    def summary_path(self) -> Path:
        return self._summary_path

    def emit(
        self,
        *,
        event_type: str,
        phase: str,
        attempt_id: int,
        candidate_seq: int,
        status: str,
        duration_ms: float = 0.0,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._seq += 1
        record: dict[str, Any] = {
            "seq": self._seq,
            "utc": utc_now_z(),
            "event_type": event_type,
            "trace_id": self._trace_id,
            "run_id": self._run_id,
            "attempt_id": attempt_id,
            "candidate_seq": candidate_seq,
            "phase": phase,
            "duration_ms": round(duration_ms, 3),
            "status": status,
            "details": details or {},
        }
        line = canonical_json_bytes(record).decode("utf-8") + "\n"
        with self._jsonl_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
        return record

    def write_summary(
        self,
        *,
        package_id: str,
        package_sha256: str,
        runtime_host: str,
        skip_direct_api: bool,
        attempts: int,
        verify_returns: int,
        final_core_verdict: str,
        recovery_outcome: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> TelemetrySummary:
        raw_jsonl = self._jsonl_path.read_bytes() if self._jsonl_path.is_file() else b""
        t_sha = sha256_hex(raw_jsonl)
        elapsed_ms = (time.monotonic() - self._started_monotonic) * 1000.0
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "advisory_only": True,
            "trace_id": self._trace_id,
            "run_id": self._run_id,
            "package_id": package_id,
            "package_sha256": package_sha256,
            "runtime_host": runtime_host,
            "skip_direct_api": skip_direct_api,
            "total_events": self._seq,
            "elapsed_ms": round(elapsed_ms, 3),
            "attempts": attempts,
            "verify_returns": verify_returns,
            "final_core_verdict": final_core_verdict,
            "recovery_outcome": recovery_outcome,
            "telemetry_sha256": t_sha,
            "generated_at": utc_now_z(),
        }
        if extra:
            payload["extra"] = extra
        self._summary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return TelemetrySummary(
            jsonl_path=self._jsonl_path,
            summary_path=self._summary_path,
            telemetry_sha256=t_sha,
            total_events=self._seq,
        )
