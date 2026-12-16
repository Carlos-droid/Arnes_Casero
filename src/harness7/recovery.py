from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ReconciliationOutcome = Literal[
    "NOT_APPLIED",
    "APPLIED_RECONCILED",
    "UNEXPLAINED_STATE",
]


@dataclass(frozen=True)
class ReconciliationDecision:
    call_id: str
    outcome: ReconciliationOutcome
    allow_retry: bool
    requires_human_escalation: bool
    reason: str


def reconcile_unknown_effect(
    *,
    call_id: str,
    base_digest: str | None,
    expected_target_digest: str | None,
    observed_digest: str,
) -> ReconciliationDecision:
    """
    Reconcilia deterministamente una intención con estado UNKNOWN_EFFECT (O-01).
    - observed == base -> NOT_APPLIED (seguro reintentar si cumple política).
    - observed == expected_target -> APPLIED_RECONCILED (prohibido duplicar).
    - distinto de ambos -> UNEXPLAINED_STATE (abortar y escalar a humano).
    """
    if base_digest is None or expected_target_digest is None:
        return ReconciliationDecision(
            call_id=call_id,
            outcome="UNEXPLAINED_STATE",
            allow_retry=False,
            requires_human_escalation=True,
            reason=(
                "La intención carece de base_digest o "
                "expected_target_digest precalculado"
            ),
        )

    if observed_digest == expected_target_digest:
        return ReconciliationDecision(
            call_id=call_id,
            outcome="APPLIED_RECONCILED",
            allow_retry=False,
            requires_human_escalation=False,
            reason=(
                "El estado observado coincide con expected_target_digest; "
                "mutación ya aplicada"
            ),
        )

    if observed_digest == base_digest:
        return ReconciliationDecision(
            call_id=call_id,
            outcome="NOT_APPLIED",
            allow_retry=True,
            requires_human_escalation=False,
            reason="El estado observado coincide con base_digest; mutación no aplicada",
        )

    return ReconciliationDecision(
        call_id=call_id,
        outcome="UNEXPLAINED_STATE",
        allow_retry=False,
        requires_human_escalation=True,
        reason=(
            f"Digest observado ({observed_digest}) no coincide ni con base "
            f"({base_digest}) ni con objetivo ({expected_target_digest})"
        ),
    )
