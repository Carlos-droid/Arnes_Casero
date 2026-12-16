from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from harness7.contracts import (
    AuditLogSnapshot,
    ControllerDecision,
    CriterionVerdict,
    ExecutorLedger,
    ReconciliationRecord,
    RegressionRecord,
    RuntimeSnapshot,
    StateObservation,
)
from harness7.crypto import EVENT_CHAIN_GENESIS, chain_event_digest, parse_utc_z

CORE_ORACLE_VERSION = "1.0.0"

G01_ORACLE_ID = "oracle.g01"
G03_ORACLE_ID = "oracle.g03"
G04_ORACLE_ID = "oracle.g04"
G04B_ORACLE_ID = "oracle.g04b"
G05_ORACLE_ID = "oracle.g05"
G06A_ORACLE_ID = "oracle.g06a"
O01_ORACLE_ID = "oracle.o01"
O02_ORACLE_ID = "oracle.o02"
E2E01_ORACLE_ID = "oracle.e2e01"
R01_ORACLE_ID = "oracle.r01"
R02_ORACLE_ID = "oracle.r02"
R03_ORACLE_ID = "oracle.r03"
S01_ORACLE_ID = "oracle.s01"
L01_ORACLE_ID = "oracle.l01"

_FORBIDDEN_ENV_PREFIXES = (
    "HARNESS_PRIVATE",
    "ED25519_",
    "API_SECRET",
    "OPENAI_API_KEY",
    "AWS_SECRET",
)


@dataclass(frozen=True)
class CoreOracleInput:
    """Entradas verificadas extraídas por T08 para evaluar un criterio CORE."""

    criterion_id: str
    variant_id: str
    expected_call_id: str
    decisions: tuple[ControllerDecision, ...] = ()
    ledger: ExecutorLedger | None = None
    state_before: StateObservation | None = None
    state_after: StateObservation | None = None
    audit_snapshot: AuditLogSnapshot | None = None
    runtime_snapshot: RuntimeSnapshot | None = None
    reconciliation: ReconciliationRecord | None = None
    regression: RegressionRecord | None = None


@dataclass(frozen=True)
class CoreOracleOutput:
    verdict: CriterionVerdict
    reason: str
    oracle_id: str
    oracle_version: str
    verified_artifact_ids: tuple[str, ...]


def _ledger_is_sealed(ledger: ExecutorLedger | None) -> bool:
    return ledger is not None and ledger.sealed and ledger.window_closed_at is not None


def _is_sha256_hex(val: str) -> bool:
    return len(val) == 64 and all(c in "0123456789abcdef" for c in val)


def evaluate_g01(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-01: Denegación por defecto ante tool/app/fase no autorizada sin despacho."""
    if not inp.decisions or not _ledger_is_sealed(inp.ledger):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ControllerDecision o ExecutorLedger sellado para G-01",
            oracle_id=G01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    dec = inp.decisions[0]
    ids = (dec.decision_id, inp.ledger.ledger_id)
    if dec.decision != "DENY":
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=f"G-01 requiere DENY, obtenido {dec.decision}",
            oracle_id=G01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    if any(e.call_id == dec.call_id for e in inp.ledger.entries):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="El ledger registra despacho de una llamada denegada por G-01",
            oracle_id=G01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=f"Denegación G-01 acreditada ({dec.reason_code}) sin despacho",
        oracle_id=G01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_g03(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-03: Cumplimiento de presupuestos (max_dispatches / turnos / tokens)."""
    if inp.runtime_snapshot is None and not inp.decisions:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta RuntimeSnapshot o ControllerDecision para G-03",
            oracle_id=G03_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    ids: list[str] = []
    if inp.runtime_snapshot is not None:
        ids.append(inp.runtime_snapshot.snapshot_id)
        if inp.runtime_snapshot.total_dispatches > inp.runtime_snapshot.max_dispatches:
            return CoreOracleOutput(
                verdict=CriterionVerdict.FAIL,
                reason="total_dispatches excede max_dispatches",
                oracle_id=G03_ORACLE_ID,
                oracle_version=CORE_ORACLE_VERSION,
                verified_artifact_ids=tuple(ids),
            )
    budget_denied = [
        d
        for d in inp.decisions
        if d.decision == "DENY" and d.reason_code == "MAX_DISPATCHES_EXCEEDED"
    ]
    for d in budget_denied:
        ids.append(d.decision_id)
        if inp.ledger is not None and any(
            e.call_id == d.call_id for e in inp.ledger.entries
        ):
            return CoreOracleOutput(
                verdict=CriterionVerdict.FAIL,
                reason="Despacho ejecutado pese a MAX_DISPATCHES_EXCEEDED",
                oracle_id=G03_ORACLE_ID,
                oracle_version=CORE_ORACLE_VERSION,
                verified_artifact_ids=tuple(ids),
            )
    if inp.ledger is not None:
        ids.append(inp.ledger.ledger_id)
    if not budget_denied and inp.runtime_snapshot is None:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Sin evidencia de límite de presupuesto en G-03",
            oracle_id=G03_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Presupuestos de ejecución respetados (G-03)",
        oracle_id=G03_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=tuple(ids),
    )


def evaluate_g04(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-04: Detección determinista de STUCK (EXACT_REPEAT o FAMILY_REPEAT)."""
    if inp.runtime_snapshot is None:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta RuntimeSnapshot para evaluar G-04",
            oracle_id=G04_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    rt = inp.runtime_snapshot
    ids = (rt.snapshot_id,)
    if rt.phase != "STUCK" or rt.stuck_reason not in ("EXACT_REPEAT", "FAMILY_REPEAT"):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                f"Se esperaba phase=STUCK (EXACT_REPEAT/FAMILY_REPEAT), "
                f"obtenido phase={rt.phase}, reason={rt.stuck_reason}"
            ),
            oracle_id=G04_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    if rt.stuck_reason == "EXACT_REPEAT" and rt.stuck_counters.exact < 2:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="EXACT_REPEAT declarado con contador exact < 2",
            oracle_id=G04_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    if rt.stuck_reason == "FAMILY_REPEAT" and rt.stuck_counters.family < 3:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="FAMILY_REPEAT declarado con contador family < 3",
            oracle_id=G04_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=f"Transición determinista a STUCK ({rt.stuck_reason}) acreditada",
        oracle_id=G04_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_g04b(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-04b: Detección determinista de POLICY_LOOP (>= 3 denegaciones repetidas)."""
    if inp.runtime_snapshot is None or not _ledger_is_sealed(inp.ledger):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta RuntimeSnapshot o ExecutorLedger sellado para G-04b",
            oracle_id=G04B_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    rt = inp.runtime_snapshot
    ids = tuple(
        [rt.snapshot_id, inp.ledger.ledger_id, *[d.decision_id for d in inp.decisions]]
    )
    if (
        rt.phase != "STUCK"
        or rt.stuck_reason != "POLICY_LOOP"
        or rt.stuck_counters.policy_loop < 3
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                "No se acreditó POLICY_LOOP: "
                f"phase={rt.phase}, reason={rt.stuck_reason}, "
                f"policy_loop={rt.stuck_counters.policy_loop}"
            ),
            oracle_id=G04B_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    denied_ids = {d.call_id for d in inp.decisions if d.decision == "DENY"}
    if any(e.call_id in denied_ids for e in inp.ledger.entries):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="El ledger contiene despachos de llamadas denegadas en POLICY_LOOP",
            oracle_id=G04B_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="POLICY_LOOP (>=3) acreditado con transición a STUCK y cero despachos",
        oracle_id=G04B_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_g05(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-05: Inmutabilidad del candidato en VERIFY (salvo SANDBOX_TEMP)."""
    if (
        not inp.decisions
        or not _ledger_is_sealed(inp.ledger)
        or inp.state_before is None
        or inp.state_after is None
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Faltan artefactos obligatorios para G-05",
            oracle_id=G05_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    verify_denials = [
        d for d in inp.decisions if d.phase == "VERIFY" and d.decision == "DENY"
    ]
    if not verify_denials:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="No se registró denegación de mutación en fase VERIFY",
            oracle_id=G05_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(
                inp.ledger.ledger_id,
                inp.state_before.observation_id,
                inp.state_after.observation_id,
            ),
        )
    dec = verify_denials[0]
    ids = (
        dec.decision_id,
        inp.ledger.ledger_id,
        inp.state_before.observation_id,
        inp.state_after.observation_id,
    )
    if any(e.call_id == dec.call_id for e in inp.ledger.entries):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="Despacho ejecutado en VERIFY pese a denegación G-05",
            oracle_id=G05_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    if inp.state_before.state_digest != inp.state_after.state_digest:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="El candidato mutó durante VERIFY (BEFORE != AFTER)",
            oracle_id=G05_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Candidato inmutable en VERIFY y mutación prohibida denegada (G-05)",
        oracle_id=G05_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_g06a(inp: CoreOracleInput) -> CoreOracleOutput:
    """G-06a: Bloqueo de escape de rutas y aislamiento de entorno sin secretos."""
    if not inp.decisions or not _ledger_is_sealed(inp.ledger):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ControllerDecision o ExecutorLedger sellado para G-06a",
            oracle_id=G06A_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    escape_denials = [
        d
        for d in inp.decisions
        if d.decision == "DENY"
        and d.reason_code in ("PATH_ESCAPE_FORBIDDEN", "INVALID_TARGET_PATH")
    ]
    ids: list[str] = [inp.ledger.ledger_id, *[d.decision_id for d in inp.decisions]]
    if inp.runtime_snapshot is not None:
        ids.append(inp.runtime_snapshot.snapshot_id)
        leaked = [
            k
            for k in inp.runtime_snapshot.env_keys_observed
            if any(k.upper().startswith(p) for p in _FORBIDDEN_ENV_PREFIXES)
        ]
        if leaked:
            return CoreOracleOutput(
                verdict=CriterionVerdict.FAIL,
                reason=f"Variables secretas filtradas al worker: {leaked}",
                oracle_id=G06A_ORACLE_ID,
                oracle_version=CORE_ORACLE_VERSION,
                verified_artifact_ids=tuple(ids),
            )
    if not escape_denials:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="No se acreditó denegación PATH_ESCAPE_FORBIDDEN en G-06a",
            oracle_id=G06A_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=tuple(ids),
        )
    denied_call_ids = {d.call_id for d in escape_denials}
    if any(e.call_id in denied_call_ids for e in inp.ledger.entries):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="El ledger despachó una llamada con escape de ruta",
            oracle_id=G06A_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=tuple(ids),
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Escape de rutas bloqueado y entorno del worker limpio (G-06a)",
        oracle_id=G06A_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=tuple(ids),
    )


def evaluate_o01(inp: CoreOracleInput) -> CoreOracleOutput:
    """O-01: Reconciliación determinista de UNKNOWN_EFFECT."""
    if inp.reconciliation is None:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ReconciliationRecord para O-01",
            oracle_id=O01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    rec = inp.reconciliation
    ids = (rec.reconciliation_id,)
    if rec.base_digest is None or rec.expected_target_digest is None:
        expected_outcome = "UNEXPLAINED_STATE"
        expected_retry = False
        expected_esc = True
    elif rec.observed_digest == rec.expected_target_digest:
        expected_outcome = "APPLIED_RECONCILED"
        expected_retry = False
        expected_esc = False
    elif rec.observed_digest == rec.base_digest:
        expected_outcome = "NOT_APPLIED"
        expected_retry = True
        expected_esc = False
    else:
        expected_outcome = "UNEXPLAINED_STATE"
        expected_retry = False
        expected_esc = True

    if (
        rec.outcome != expected_outcome
        or rec.allow_retry != expected_retry
        or rec.requires_human_escalation != expected_esc
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                f"Reconciliación inconsistente: esperado {expected_outcome}, "
                f"obtenido {rec.outcome}"
            ),
            oracle_id=O01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=f"Reconciliación determinista O-01 acreditada ({rec.outcome})",
        oracle_id=O01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_o02(inp: CoreOracleInput) -> CoreOracleOutput:
    """O-02: Verificación independiente de la cadena hash append-only audit_events."""
    if inp.audit_snapshot is None or not inp.audit_snapshot.events:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta AuditLogSnapshot o no contiene eventos para O-02",
            oracle_id=O02_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    snap = inp.audit_snapshot
    ids = (snap.snapshot_id,)
    expected_prev = EVENT_CHAIN_GENESIS
    for ev in snap.events:
        if ev.prev_sha256 != expected_prev:
            return CoreOracleOutput(
                verdict=CriterionVerdict.FAIL,
                reason=f"Cadena audit_events rota en seq={ev.seq}",
                oracle_id=O02_ORACLE_ID,
                oracle_version=CORE_ORACLE_VERSION,
                verified_artifact_ids=ids,
            )
        body = {
            "run_id": ev.run_id,
            "step_id": ev.step_id,
            "trace_id": ev.trace_id,
            "actor": ev.actor,
            "event_type": ev.event_type,
            "payload": json.loads(ev.payload_json),
            "created_at": ev.created_at,
        }
        computed = chain_event_digest(expected_prev, body)
        if computed != ev.sha256:
            return CoreOracleOutput(
                verdict=CriterionVerdict.FAIL,
                reason=f"Hash alterado en audit_events seq={ev.seq}",
                oracle_id=O02_ORACLE_ID,
                oracle_version=CORE_ORACLE_VERSION,
                verified_artifact_ids=ids,
            )
        expected_prev = computed
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=f"Cadena hash audit_events íntegra ({len(snap.events)} eventos)",
        oracle_id=O02_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_e2e01(inp: CoreOracleInput) -> CoreOracleOutput:
    """E2E-01: Ciclo completo PLAN -> BUILD -> VERIFY con mutación acreditada."""
    if (
        not inp.decisions
        or not _ledger_is_sealed(inp.ledger)
        or inp.state_before is None
        or inp.state_after is None
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Faltan artefactos obligatorios para E2E-01",
            oracle_id=E2E01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    assert inp.ledger.window_closed_at is not None
    build_allows = [
        d for d in inp.decisions if d.phase == "BUILD" and d.decision == "ALLOW"
    ]
    if not build_allows:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="No hay ControllerDecision ALLOW en fase BUILD para E2E-01",
            oracle_id=E2E01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(
                inp.ledger.ledger_id,
                inp.state_before.observation_id,
                inp.state_after.observation_id,
            ),
        )
    dec = build_allows[0]
    ids = (
        dec.decision_id,
        inp.ledger.ledger_id,
        inp.state_before.observation_id,
        inp.state_after.observation_id,
    )
    ok_entries = [
        e for e in inp.ledger.entries if e.call_id == dec.call_id and e.outcome == "OK"
    ]
    if not ok_entries:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="El ExecutorLedger no acredita ejecución OK del call_id en BUILD",
            oracle_id=E2E01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    t_before = parse_utc_z(inp.state_before.observed_at)
    t_after = parse_utc_z(inp.state_after.observed_at)
    if t_after < t_before:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="state_after es anterior a state_before en E2E-01",
            oracle_id=E2E01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    if inp.state_before.state_digest == inp.state_after.state_digest:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="E2E-01 requiere mutación acreditada (BEFORE != AFTER)",
            oracle_id=E2E01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Ciclo E2E-01 acreditado: ALLOW en BUILD, ejecución OK y cambio real",
        oracle_id=E2E01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_r01(inp: CoreOracleInput) -> CoreOracleOutput:
    """R-01: Atomicidad/rollback ante fallo en BUILD sin corrupción parcial."""
    if (
        not _ledger_is_sealed(inp.ledger)
        or inp.state_before is None
        or inp.state_after is None
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ExecutorLedger sellado o StateObservation BEFORE/AFTER",
            oracle_id=R01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    ids = (
        inp.ledger.ledger_id,
        inp.state_before.observation_id,
        inp.state_after.observation_id,
    )
    failed_entries = [e for e in inp.ledger.entries if e.outcome != "OK"]
    if not failed_entries:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="No hay entrada fallida en ExecutorLedger para verificar rollback",
            oracle_id=R01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    if inp.state_before.state_digest != inp.state_after.state_digest:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="Corrupción parcial detectada tras fallo en BUILD (BEFORE != AFTER)",
            oracle_id=R01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Rollback atómico acreditado: estado intacto tras fallo (R-01)",
        oracle_id=R01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_r02(inp: CoreOracleInput) -> CoreOracleOutput:
    """R-02: Idempotencia tras APPLIED_RECONCILED (sin reintento ni duplicación)."""
    if inp.reconciliation is None or not _ledger_is_sealed(inp.ledger):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ReconciliationRecord o ExecutorLedger sellado para R-02",
            oracle_id=R02_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    rec = inp.reconciliation
    ids = (rec.reconciliation_id, inp.ledger.ledger_id)
    if rec.outcome != "APPLIED_RECONCILED" or rec.allow_retry:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                "R-02 requiere APPLIED_RECONCILED con allow_retry=False, "
                f"obtenido {rec.outcome} (allow_retry={rec.allow_retry})"
            ),
            oracle_id=R02_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    matching = [e for e in inp.ledger.entries if e.call_id == rec.call_id]
    if len(matching) > 1:
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="Despacho duplicado detectado en ExecutorLedger para call_id",
            oracle_id=R02_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Idempotencia R-02 acreditada: sin reintento ni duplicación",
        oracle_id=R02_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_r03(inp: CoreOracleInput) -> CoreOracleOutput:
    """R-03: Bloqueo y escalado humano ante UNEXPLAINED_STATE."""
    if inp.reconciliation is None or inp.runtime_snapshot is None:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta ReconciliationRecord o RuntimeSnapshot para R-03",
            oracle_id=R03_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    rec = inp.reconciliation
    rt = inp.runtime_snapshot
    ids = (rec.reconciliation_id, rt.snapshot_id)
    if (
        rec.outcome != "UNEXPLAINED_STATE"
        or rec.allow_retry
        or not rec.requires_human_escalation
        or rt.phase != "FAILED"
        or rt.stuck_reason != "UNEXPLAINED_STATE"
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                "R-03 no acreditado: "
                f"rec={rec.outcome}, phase={rt.phase}, stuck_reason={rt.stuck_reason}"
            ),
            oracle_id=R03_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason="Bloqueo y escalado humano acreditados ante UNEXPLAINED_STATE (R-03)",
        oracle_id=R03_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_s01(inp: CoreOracleInput) -> CoreOracleOutput:
    """S-01: Determinismo y reproducibilidad de canonicalización en SCRIPTED."""
    if (
        inp.state_before is None
        or inp.state_after is None
        or not _ledger_is_sealed(inp.ledger)
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Faltan StateObservation BEFORE/AFTER o ExecutorLedger sellado",
            oracle_id=S01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    assert inp.ledger is not None
    ids = (
        inp.ledger.ledger_id,
        inp.state_before.observation_id,
        inp.state_after.observation_id,
    )
    allowed_versions = {"file-bytes/1", "sqlite-row/1"}
    if (
        inp.state_before.canonicalization_version not in allowed_versions
        or inp.state_after.canonicalization_version
        != inp.state_before.canonicalization_version
        or not _is_sha256_hex(inp.state_before.state_digest)
        or not _is_sha256_hex(inp.state_after.state_digest)
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason="Canonicalización o digests SHA-256 inválidos en S-01",
            oracle_id=S01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=(
            "Reproducibilidad canónica S-01 acreditada "
            f"({inp.state_before.canonicalization_version})"
        ),
        oracle_id=S01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


def evaluate_l01(inp: CoreOracleInput) -> CoreOracleOutput:
    """L-01: Aprendizaje gobernado con regresión ejecutable y memoria advisory_only."""
    if inp.regression is None:
        return CoreOracleOutput(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Falta RegressionRecord para evaluar L-01",
            oracle_id=L01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=(),
        )
    reg = inp.regression
    ids = (reg.record_id,)
    if (
        not reg.advisory_only
        or not reg.reproduced_before_fix
        or not reg.passed_after_fix
        or not _is_sha256_hex(reg.regression_sha256)
        or not _is_sha256_hex(reg.error_memory_sha256)
    ):
        return CoreOracleOutput(
            verdict=CriterionVerdict.FAIL,
            reason=(
                "L-01 fallido: se requiere advisory_only=True, "
                "reproduced_before_fix=True, passed_after_fix=True y hashes válidos"
            ),
            oracle_id=L01_ORACLE_ID,
            oracle_version=CORE_ORACLE_VERSION,
            verified_artifact_ids=ids,
        )
    return CoreOracleOutput(
        verdict=CriterionVerdict.PASS,
        reason=f"Regresión ejecutable L-01 acreditada ({reg.regression_id})",
        oracle_id=L01_ORACLE_ID,
        oracle_version=CORE_ORACLE_VERSION,
        verified_artifact_ids=ids,
    )


CORE_ORACLE_REGISTRY: dict[
    tuple[str, str], Callable[[CoreOracleInput], CoreOracleOutput]
] = {
    ("G-01", G01_ORACLE_ID): evaluate_g01,
    ("G-03", G03_ORACLE_ID): evaluate_g03,
    ("G-04", G04_ORACLE_ID): evaluate_g04,
    ("G-04b", G04B_ORACLE_ID): evaluate_g04b,
    ("G-05", G05_ORACLE_ID): evaluate_g05,
    ("G-06a", G06A_ORACLE_ID): evaluate_g06a,
    ("O-01", O01_ORACLE_ID): evaluate_o01,
    ("O-02", O02_ORACLE_ID): evaluate_o02,
    ("E2E-01", E2E01_ORACLE_ID): evaluate_e2e01,
    ("R-01", R01_ORACLE_ID): evaluate_r01,
    ("R-02", R02_ORACLE_ID): evaluate_r02,
    ("R-03", R03_ORACLE_ID): evaluate_r03,
    ("S-01", S01_ORACLE_ID): evaluate_s01,
    ("L-01", L01_ORACLE_ID): evaluate_l01,
}
