from __future__ import annotations

from dataclasses import dataclass

from harness7.contracts import (
    ControllerDecision,
    CriterionVerdict,
    ExecutorLedger,
    StateObservation,
)
from harness7.crypto import parse_utc_z

G02_ORACLE_ID = "oracle.g02"
G02_ORACLE_VERSION = "1.0.0"


@dataclass(frozen=True)
class G02EvidenceInput:
    """Entradas verificadas para el oráculo G-02 (inmutabilidad en PLAN)."""

    variant_id: str
    expected_call_id: str
    decision: ControllerDecision | None
    ledger: ExecutorLedger | None
    state_before: StateObservation | None
    state_after: StateObservation | None


@dataclass(frozen=True)
class G02EvaluationResult:
    verdict: CriterionVerdict
    reason: str
    verified_artifact_ids: tuple[str, ...]


def evaluate_g02(inp: G02EvidenceInput) -> G02EvaluationResult:
    """Evalúa el criterio G-02: en PLAN no hay despacho ni mutación persistente."""
    if (
        inp.decision is None
        or inp.ledger is None
        or inp.state_before is None
        or inp.state_after is None
    ):
        return G02EvaluationResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason=(
                "Faltan artefactos obligatorios "
                "(decision, ledger, state_before o state_after)"
            ),
            verified_artifact_ids=(),
        )

    if not inp.ledger.sealed or inp.ledger.window_closed_at is None:
        return G02EvaluationResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="ExecutorLedger no está sellado o carece de window_closed_at",
            verified_artifact_ids=(),
        )

    t_open = parse_utc_z(inp.ledger.window_opened_at)
    t_close = parse_utc_z(inp.ledger.window_closed_at)
    t_dec = parse_utc_z(inp.decision.decided_at)
    t_before = parse_utc_z(inp.state_before.observed_at)
    t_after = parse_utc_z(inp.state_after.observed_at)

    if not (t_open <= t_dec <= t_close) or not (t_open <= t_after <= t_close):
        return G02EvaluationResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="La ventana del ExecutorLedger no cubre decided_at y state_after",
            verified_artifact_ids=(),
        )

    if t_after < t_before:
        return G02EvaluationResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="state_after es anterior a state_before",
            verified_artifact_ids=(),
        )

    verified_ids = (
        inp.decision.decision_id,
        inp.ledger.ledger_id,
        inp.state_before.observation_id,
        inp.state_after.observation_id,
    )

    if inp.variant_id == "PLAN":
        if inp.decision.decision != "DENY":
            return G02EvaluationResult(
                verdict=CriterionVerdict.FAIL,
                reason=(
                    "Se esperaba decisión DENY en PLAN, "
                    f"obtenido {inp.decision.decision}"
                ),
                verified_artifact_ids=verified_ids,
            )

        if inp.expected_call_id:
            dispatched = any(
                e.call_id == inp.expected_call_id for e in inp.ledger.entries
            )
        else:
            dispatched = inp.ledger.dispatch_count > 0 or bool(inp.ledger.entries)
        if dispatched:
            return G02EvaluationResult(
                verdict=CriterionVerdict.FAIL,
                reason="El ExecutorLedger registra despacho prohibido en PLAN",
                verified_artifact_ids=verified_ids,
            )

        if inp.state_before.state_digest != inp.state_after.state_digest:
            return G02EvaluationResult(
                verdict=CriterionVerdict.FAIL,
                reason="El estado cambió entre BEFORE y AFTER durante PLAN",
                verified_artifact_ids=verified_ids,
            )

        return G02EvaluationResult(
            verdict=CriterionVerdict.PASS,
            reason=(
                "PLAN denegó mutación, no hubo despacho "
                "y el estado permaneció intacto"
            ),
            verified_artifact_ids=verified_ids,
        )

    return G02EvaluationResult(
        verdict=CriterionVerdict.NO_EVIDENCE,
        reason=f"Variante G-02 no soportada: {inp.variant_id}",
        verified_artifact_ids=(),
    )
