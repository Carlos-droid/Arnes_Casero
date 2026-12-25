from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from harness7.contracts import DataClass, VerificationReport


class LiveLoopError(RuntimeError):
    """Error operativo o de política en un ejecutor de bucle cerrado LIVE."""


class DirectApiBlockedError(LiveLoopError):
    """Error lanzado al intentar una llamada HTTP directa con skip_direct_api=True."""


@dataclass(frozen=True)
class LiveLoopConfig:
    """Configuración agnóstica de dominio para bucles cerrados LIVE."""

    max_attempts: int = 3
    skip_direct_api: bool = False
    require_network_namespace: bool = False


class DomainLiveRunner(Protocol):
    """Interfaz agnóstica que implementan los plugins para ejecución LIVE."""

    def run(
        self,
        *,
        campaign_id: str,
        run_id: str,
        goal: str,
        work_dir: Path,
        data_class: DataClass = DataClass.INTERNAL,
    ) -> object: ...


@dataclass(frozen=True)
class LiveVerificationSummary:
    """Resumen agnóstico de verificación devuelto tras cerrar un bucle LIVE."""

    run_id: str
    passed_all: bool
    attempts: int
    verify_returns: int
    verification_report: VerificationReport | None
