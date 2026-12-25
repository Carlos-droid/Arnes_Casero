from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness7.acceptance import AcceptanceService
from harness7.contracts import (
    AuditEventEntry,
    AuditLogSnapshot,
    ControllerDecision,
    ReconciliationRecord,
    RunContext,
    RuntimeSnapshot,
    StuckCounters,
    TokenReservation,
)
from harness7.crypto import (
    EVENT_CHAIN_GENESIS,
    canonical_json_bytes,
    chain_event_digest,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.policy import PhaseName, PolicyEngine
from harness7.recovery import ReconciliationDecision, reconcile_unknown_effect
from harness7.store import connect_sqlite
from harness7.supervisor import ExecutionSupervisor

CONTROLLER_DDL = """
CREATE TABLE IF NOT EXISTS run_runtime (
    run_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL CHECK (
        phase IN (
            'PLAN', 'BUILD', 'VERIFY', 'WAITING_APPROVAL',
            'DONE', 'STUCK', 'CANCELLED', 'FAILED'
        )
    ),
    stuck_reason TEXT,
    plan_turns INTEGER NOT NULL DEFAULT 0,
    plan_tokens INTEGER NOT NULL DEFAULT 0,
    build_turns INTEGER NOT NULL DEFAULT 0,
    build_tokens INTEGER NOT NULL DEFAULT 0,
    verify_turns INTEGER NOT NULL DEFAULT 0,
    verify_tokens INTEGER NOT NULL DEFAULT 0,
    total_dispatches INTEGER NOT NULL DEFAULT 0,
    max_dispatches INTEGER NOT NULL DEFAULT 50,
    observed_cost_eur REAL NOT NULL DEFAULT 0.0,
    max_cost_eur REAL,
    active_ms INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stuck_counters (
    run_id TEXT NOT NULL,
    counter_type TEXT NOT NULL CHECK (
        counter_type IN ('EXACT', 'FAMILY', 'POLICY_LOOP')
    ),
    fingerprint TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (run_id, counter_type, fingerprint)
);

CREATE TABLE IF NOT EXISTS call_intentions (
    call_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    idempotency_key TEXT,
    phase TEXT NOT NULL,
    application_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    exact_fingerprint TEXT NOT NULL,
    family_fingerprint TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('ALLOW', 'DENY')),
    reason_code TEXT NOT NULL,
    base_digest TEXT,
    expected_target_digest TEXT,
    status TEXT NOT NULL CHECK (
        status IN (
            'DENIED', 'RESERVED', 'EXECUTED', 'UNKNOWN_EFFECT',
            'APPLIED_RECONCILED', 'NOT_APPLIED', 'UNEXPLAINED_STATE'
        )
    ),
    decided_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step_id TEXT,
    trace_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_sha256 TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

PHASE_TURN_LIMITS: dict[PhaseName, int] = {
    "PLAN": 10,
    "BUILD": 30,
    "VERIFY": 5,
}

PHASE_TOKEN_LIMITS: dict[PhaseName, int] = {
    "PLAN": 50_000,
    "BUILD": 200_000,
    "VERIFY": 30_000,
}

ALLOWED_PHASE_TRANSITIONS: dict[str, frozenset[PhaseName]] = {
    "PLAN": frozenset({"BUILD"}),
    "BUILD": frozenset({"VERIFY"}),
    "VERIFY": frozenset({"BUILD"}),
}

EXACT_STUCK_THRESHOLD = 2
FAMILY_STUCK_THRESHOLD = 3
POLICY_LOOP_THRESHOLD = 3


class ControllerError(RuntimeError):
    """Error operativo en el controlador determinista."""


@dataclass(frozen=True)
class DispatchOutcome:
    decision: ControllerDecision
    executed: bool
    worker_output: dict[str, Any]
    runtime_status: str
    stuck_reason: str | None


class HarnessController:
    """Controlador determinista: autorización, presupuestos, STUCK y auditoría."""

    def __init__(
        self,
        *,
        db_path: Path,
        controller_private_key_hex: str,
        acceptance_service: AcceptanceService,
        policy_engine: PolicyEngine,
    ) -> None:
        self._db_path = db_path
        self._private_key_hex = controller_private_key_hex
        self._acceptance = acceptance_service
        self._policy = policy_engine
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.executescript(CONTROLLER_DDL)
        finally:
            conn.close()

    def init_run(
        self,
        run_id: str,
        *,
        max_dispatches: int = 50,
        max_cost_eur: float | None = None,
    ) -> None:
        context, _ = self._acceptance.get_run_state(run_id)
        self._acceptance.start(run_id)
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO run_runtime (
                        run_id, phase, stuck_reason,
                        plan_turns, plan_tokens, build_turns, build_tokens,
                        verify_turns, verify_tokens, total_dispatches,
                        max_dispatches, observed_cost_eur, max_cost_eur,
                        active_ms, updated_at
                    ) VALUES (?, 'PLAN', NULL, 0, 0, 0, 0, 0, 0, 0, ?, 0.0, ?, 0, ?)
                    """,
                    (run_id, max_dispatches, max_cost_eur, now_z),
                )
                self._append_audit_tx(
                    conn=conn,
                    run_id=run_id,
                    step_id=None,
                    trace_id=context.trace_id,
                    actor="controller",
                    event_type="RUN_STARTED",
                    payload={
                        "profile_id": context.profile_id,
                        "mode": context.mode.value,
                    },
                )
        finally:
            conn.close()

    def set_phase(self, run_id: str, target_phase: PhaseName) -> None:
        context, _ = self._acceptance.get_run_state(run_id)
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    "SELECT phase FROM run_runtime WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise ControllerError(
                        f"run_id no inicializado en controlador: {run_id}"
                    )
                current = str(row["phase"])
                if current in ("STUCK", "CANCELLED", "FAILED", "DONE"):
                    raise ControllerError(
                        f"No se puede cambiar fase desde estado terminal {current}"
                    )
                allowed_targets = ALLOWED_PHASE_TRANSITIONS.get(current, frozenset())
                if target_phase not in allowed_targets:
                    raise ControllerError(
                        f"Transición de fase inválida: {current} -> {target_phase}"
                    )
                if current == "VERIFY" and target_phase == "BUILD":
                    self._acceptance.record_verify_return(run_id)
                conn.execute(
                    "UPDATE run_runtime SET phase = ?, updated_at = ? WHERE run_id = ?",
                    (target_phase, now_z, run_id),
                )
                self._append_audit_tx(
                    conn=conn,
                    run_id=run_id,
                    step_id=None,
                    trace_id=context.trace_id,
                    actor="controller",
                    event_type="PHASE_CHANGED",
                    payload={"from": current, "to": target_phase},
                )
        finally:
            conn.close()

    def cancel_run(self, run_id: str, reason: str = "EMERGENCY_STOP") -> None:
        context, _ = self._acceptance.get_run_state(run_id)
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE run_runtime
                    SET phase = 'CANCELLED', stuck_reason = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (reason, now_z, run_id),
                )
                self._append_audit_tx(
                    conn=conn,
                    run_id=run_id,
                    step_id=None,
                    trace_id=context.trace_id,
                    actor="controller",
                    event_type="RUN_CANCELLED",
                    payload={"reason": reason},
                )
        finally:
            conn.close()
        self._acceptance.abort(run_id)

    def reserve_llm_turn(
        self,
        *,
        run_id: str,
        estimated_input_tokens: int,
        configured_max_output_tokens: int,
        min_useful_output_tokens: int = 256,
    ) -> int:
        """
        Reserva tokens antes de despachar turno LLM y devuelve
        effective_max_output_tokens.
        Aplica headroom 1.10 en entrada y ajusta salida al saldo restante de la fase.
        """
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    "SELECT * FROM run_runtime WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise ControllerError(f"run_id no inicializado: {run_id}")
                phase_str = str(row["phase"])
                if phase_str not in ("PLAN", "BUILD", "VERIFY"):
                    raise ControllerError(
                        f"No se admiten turnos LLM en estado {phase_str}"
                    )
                phase: PhaseName = phase_str  # type: ignore[assignment]

                turn_col = f"{phase.lower()}_turns"
                tok_col = f"{phase.lower()}_tokens"
                used_turns = int(row[turn_col])
                used_tokens = int(row[tok_col])

                if used_turns + 1 > PHASE_TURN_LIMITS[phase]:
                    raise ControllerError(f"Presupuesto de turnos agotado en {phase}")

                input_with_headroom = int(estimated_input_tokens * 1.10) + 1
                remaining = (
                    PHASE_TOKEN_LIMITS[phase] - used_tokens - input_with_headroom
                )
                effective_out = min(configured_max_output_tokens, remaining)
                if effective_out < min_useful_output_tokens:
                    raise ControllerError(
                        f"Presupuesto de tokens insuficiente en {phase}"
                    )

                reserved_total = input_with_headroom + effective_out
                conn.execute(
                    f"""
                    UPDATE run_runtime
                    SET {turn_col} = ?, {tok_col} = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (used_turns + 1, used_tokens + reserved_total, now_z, run_id),
                )
                return effective_out
        finally:
            conn.close()

    def execute_tool_call(
        self,
        *,
        run_id: str,
        step_id: str,
        call_id: str,
        tool_name: str,
        tool_version: str,
        arguments: dict[str, Any],
        supervisor: ExecutionSupervisor,
        idempotency_key: str | None = None,
        base_digest: str | None = None,
        expected_target_digest: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> DispatchOutcome:
        context, _ = self._acceptance.get_run_state(run_id)
        req_sha = sha256_hex(
            canonical_json_bytes(
                {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "tool_version": tool_version,
                    "arguments": arguments,
                }
            )
        )
        now_z = utc_now_z()

        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                runtime = conn.execute(
                    "SELECT * FROM run_runtime WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if runtime is None:
                    raise ControllerError(f"run_id no inicializado: {run_id}")

                cur_phase_str = str(runtime["phase"])
                if cur_phase_str in (
                    "CANCELLED",
                    "STUCK",
                    "FAILED",
                    "DONE",
                    "WAITING_APPROVAL",
                ):
                    decision = self._build_signed_decision(
                        context=context,
                        call_id=call_id,
                        request_sha256=req_sha,
                        tool_name=tool_name,
                        tool_version=tool_version,
                        phase="PLAN",
                        decision="DENY",
                        reason_code=f"TERMINAL_OR_BLOCKED_STATE_{cur_phase_str}",
                        decided_at=now_z,
                        reservation=None,
                        stuck_counters=StuckCounters(),
                    )
                    return DispatchOutcome(
                        decision=decision,
                        executed=False,
                        worker_output={},
                        runtime_status=cur_phase_str,
                        stuck_reason=runtime["stuck_reason"],
                    )

                phase: PhaseName = cur_phase_str  # type: ignore[assignment]
                total_dispatches = int(runtime["total_dispatches"])
                max_dispatches = int(runtime["max_dispatches"])

                policy_res = self._policy.evaluate_tool_request(
                    context=context,
                    phase=phase,
                    tool_name=tool_name,
                    tool_version=tool_version,
                    arguments=arguments,
                )

                if total_dispatches >= max_dispatches:
                    counters = self._read_stuck_snapshot(
                        conn,
                        run_id,
                        policy_res.exact_fingerprint,
                        policy_res.family_fingerprint,
                    )
                    decision = self._build_signed_decision(
                        context=context,
                        call_id=call_id,
                        request_sha256=req_sha,
                        tool_name=tool_name,
                        tool_version=tool_version,
                        phase=phase,
                        decision="DENY",
                        reason_code="MAX_DISPATCHES_EXCEEDED",
                        decided_at=now_z,
                        reservation=None,
                        stuck_counters=counters,
                    )
                    self._persist_intention_tx(
                        conn=conn,
                        call_id=call_id,
                        run_id=run_id,
                        step_id=step_id,
                        idempotency_key=idempotency_key,
                        phase=phase,
                        application_id=context.application_id,
                        tool_name=tool_name,
                        tool_version=tool_version,
                        request_sha256=req_sha,
                        exact_fp=policy_res.exact_fingerprint,
                        family_fp=policy_res.family_fingerprint,
                        decision="DENY",
                        reason_code="MAX_DISPATCHES_EXCEEDED",
                        base_digest=base_digest,
                        expected_target_digest=expected_target_digest,
                        status="DENIED",
                        decided_at=now_z,
                    )
                    return DispatchOutcome(
                        decision=decision,
                        executed=False,
                        worker_output={},
                        runtime_status=phase,
                        stuck_reason=None,
                    )

                if not policy_res.allowed:
                    loop_count = self._increment_counter_tx(
                        conn, run_id, "POLICY_LOOP", policy_res.exact_fingerprint
                    )
                    counters = self._read_stuck_snapshot(
                        conn,
                        run_id,
                        policy_res.exact_fingerprint,
                        policy_res.family_fingerprint,
                    )
                    new_status: str = phase
                    stuck_reason: str | None = None
                    if loop_count >= POLICY_LOOP_THRESHOLD:
                        new_status = "STUCK"
                        stuck_reason = "POLICY_LOOP"
                        conn.execute(
                            """
                            UPDATE run_runtime
                            SET phase = 'STUCK', stuck_reason = 'POLICY_LOOP',
                                updated_at = ?
                            WHERE run_id = ?
                            """,
                            (now_z, run_id),
                        )

                    decision = self._build_signed_decision(
                        context=context,
                        call_id=call_id,
                        request_sha256=req_sha,
                        tool_name=tool_name,
                        tool_version=tool_version,
                        phase=phase,
                        decision="DENY",
                        reason_code=policy_res.reason_code,
                        decided_at=now_z,
                        reservation=None,
                        stuck_counters=counters,
                    )
                    self._persist_intention_tx(
                        conn=conn,
                        call_id=call_id,
                        run_id=run_id,
                        step_id=step_id,
                        idempotency_key=idempotency_key,
                        phase=phase,
                        application_id=context.application_id,
                        tool_name=tool_name,
                        tool_version=tool_version,
                        request_sha256=req_sha,
                        exact_fp=policy_res.exact_fingerprint,
                        family_fp=policy_res.family_fingerprint,
                        decision="DENY",
                        reason_code=policy_res.reason_code,
                        base_digest=base_digest,
                        expected_target_digest=expected_target_digest,
                        status="DENIED",
                        decided_at=now_z,
                    )
                    self._append_audit_tx(
                        conn=conn,
                        run_id=run_id,
                        step_id=step_id,
                        trace_id=context.trace_id,
                        actor="controller",
                        event_type="TOOL_DENIED",
                        payload={
                            "call_id": call_id,
                            "reason_code": policy_res.reason_code,
                            "policy_loop": loop_count,
                        },
                    )
                    return DispatchOutcome(
                        decision=decision,
                        executed=False,
                        worker_output={},
                        runtime_status=new_status,
                        stuck_reason=stuck_reason,
                    )

                # ALLOW: Reservar y persistir intención en una única transacción
                # antes de despachar
                counters = self._read_stuck_snapshot(
                    conn,
                    run_id,
                    policy_res.exact_fingerprint,
                    policy_res.family_fingerprint,
                )
                reservation = TokenReservation(
                    reserved_input_tokens=0,
                    reserved_output_tokens=0,
                    reserved_cost_eur=0.0,
                )
                decision = self._build_signed_decision(
                    context=context,
                    call_id=call_id,
                    request_sha256=req_sha,
                    tool_name=tool_name,
                    tool_version=tool_version,
                    phase=phase,
                    decision="ALLOW",
                    reason_code="ALLOW",
                    decided_at=now_z,
                    reservation=reservation,
                    stuck_counters=counters,
                )
                conn.execute(
                    """
                    UPDATE run_runtime
                    SET total_dispatches = total_dispatches + 1, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (now_z, run_id),
                )
                self._persist_intention_tx(
                    conn=conn,
                    call_id=call_id,
                    run_id=run_id,
                    step_id=step_id,
                    idempotency_key=idempotency_key,
                    phase=phase,
                    application_id=context.application_id,
                    tool_name=tool_name,
                    tool_version=tool_version,
                    request_sha256=req_sha,
                    exact_fp=policy_res.exact_fingerprint,
                    family_fp=policy_res.family_fingerprint,
                    decision="ALLOW",
                    reason_code="ALLOW",
                    base_digest=base_digest,
                    expected_target_digest=expected_target_digest,
                    status="RESERVED",
                    decided_at=now_z,
                )
        finally:
            conn.close()

        # Ejecución aislada fuera de la transacción SQLite
        worker_args = dict(arguments)
        if policy_res.resolved_target is not None:
            worker_args["resolved_target"] = policy_res.resolved_target

        inv = supervisor.dispatch(
            call_id=call_id,
            phase=phase,
            tool_name=tool_name,
            tool_version=tool_version,
            arguments=worker_args,
            timeout_seconds=timeout_seconds,
        )

        # Registro de resultado y actualización de STUCK
        done_z = utc_now_z()
        final_status: str = phase
        final_stuck_reason: str | None = None

        conn2 = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn2:
                intention_status = (
                    "EXECUTED" if inv.outcome == "OK" else "UNKNOWN_EFFECT"
                )
                conn2.execute(
                    """
                    UPDATE call_intentions
                    SET status = ?, completed_at = ?
                    WHERE call_id = ?
                    """,
                    (intention_status, done_z, call_id),
                )

                if inv.outcome != "OK":
                    exact_cnt = self._increment_counter_tx(
                        conn2, run_id, "EXACT", policy_res.exact_fingerprint
                    )
                    fam_key = f"{policy_res.family_fingerprint}:{inv.outcome}"
                    fam_cnt = self._increment_counter_tx(
                        conn2, run_id, "FAMILY", fam_key
                    )
                    if exact_cnt >= EXACT_STUCK_THRESHOLD:
                        final_status = "STUCK"
                        final_stuck_reason = "EXACT_REPEAT"
                    elif fam_cnt >= FAMILY_STUCK_THRESHOLD:
                        final_status = "STUCK"
                        final_stuck_reason = "FAMILY_REPEAT"

                    if final_status == "STUCK":
                        conn2.execute(
                            """
                            UPDATE run_runtime
                            SET phase = 'STUCK', stuck_reason = ?, updated_at = ?
                            WHERE run_id = ?
                            """,
                            (final_stuck_reason, done_z, run_id),
                        )

                self._append_audit_tx(
                    conn=conn2,
                    run_id=run_id,
                    step_id=step_id,
                    trace_id=context.trace_id,
                    actor="controller",
                    event_type="TOOL_COMPLETED",
                    payload={
                        "call_id": call_id,
                        "outcome": inv.outcome,
                        "runtime_status": final_status,
                    },
                )
        finally:
            conn2.close()

        return DispatchOutcome(
            decision=decision,
            executed=True,
            worker_output=inv.output,
            runtime_status=final_status,
            stuck_reason=final_stuck_reason,
        )

    def reconcile_call(
        self, *, call_id: str, observed_digest: str
    ) -> ReconciliationDecision:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    """
                    SELECT run_id, base_digest, expected_target_digest, status
                    FROM call_intentions WHERE call_id = ?
                    """,
                    (call_id,),
                ).fetchone()
                if row is None:
                    raise ControllerError(
                        f"call_id inexistente para reconciliación: {call_id}"
                    )

                rec = reconcile_unknown_effect(
                    call_id=call_id,
                    base_digest=row["base_digest"],
                    expected_target_digest=row["expected_target_digest"],
                    observed_digest=observed_digest,
                )
                conn.execute(
                    "UPDATE call_intentions SET status = ?, completed_at = ? "
                    "WHERE call_id = ?",
                    (rec.outcome, now_z, call_id),
                )
                if rec.requires_human_escalation:
                    conn.execute(
                        """
                        UPDATE run_runtime
                        SET phase = 'FAILED', stuck_reason = 'UNEXPLAINED_STATE',
                            updated_at = ?
                        WHERE run_id = ?
                        """,
                        (now_z, str(row["run_id"])),
                    )
                return rec
        finally:
            conn.close()

    def verify_audit_chain(self, run_id: str) -> bool:
        """Verifica la cadena hash append-only en audit_events (A06 / O-02)."""
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            rows = conn.execute(
                """
                SELECT seq, run_id, step_id, trace_id, actor, event_type,
                       payload_json, prev_sha256, sha256, created_at
                FROM audit_events
                WHERE run_id = ?
                ORDER BY seq ASC
                """,
                (run_id,),
            ).fetchall()
        finally:
            conn.close()

        expected_prev = EVENT_CHAIN_GENESIS
        for r in rows:
            if str(r["prev_sha256"]) != expected_prev:
                return False
            body = {
                "run_id": str(r["run_id"]),
                "step_id": r["step_id"],
                "trace_id": str(r["trace_id"]),
                "actor": str(r["actor"]),
                "event_type": str(r["event_type"]),
                "payload": json.loads(str(r["payload_json"])),
                "created_at": str(r["created_at"]),
            }
            computed = chain_event_digest(expected_prev, body)
            if computed != str(r["sha256"]):
                return False
            expected_prev = computed
        return True

    def export_audit_snapshot(self, run_id: str) -> AuditLogSnapshot:
        """Exporta y firma un AuditLogSnapshot de audit_events para T08 (O-02)."""
        context, _ = self._acceptance.get_run_state(run_id)
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            rows = conn.execute(
                """
                SELECT seq, run_id, step_id, trace_id, actor, event_type,
                       payload_json, prev_sha256, sha256, created_at
                FROM audit_events
                WHERE run_id = ?
                ORDER BY seq ASC
                """,
                (run_id,),
            ).fetchall()
        finally:
            conn.close()

        events = [
            AuditEventEntry(
                seq=int(r["seq"]),
                run_id=str(r["run_id"]),
                step_id=None if r["step_id"] is None else str(r["step_id"]),
                trace_id=str(r["trace_id"]),
                actor=str(r["actor"]),
                event_type=str(r["event_type"]),
                payload_json=str(r["payload_json"]),
                prev_sha256=str(r["prev_sha256"]),
                sha256=str(r["sha256"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "snapshot_id": f"audit-{uuid.uuid4().hex[:12]}",
            "run_id": run_id,
            "attempt_id": context.attempt_id,
            "captured_at": utc_now_z(),
            "events": [json.loads(e.model_dump_json()) for e in events],
        }
        sig_hex = sign_attestation(payload, self._private_key_hex)
        return AuditLogSnapshot.model_validate({**payload, "signature_hex": sig_hex})

    def export_runtime_snapshot(
        self,
        run_id: str,
        *,
        env_keys_observed: list[str] | None = None,
    ) -> RuntimeSnapshot:
        """Exporta y firma un RuntimeSnapshot de run_runtime + stuck_counters."""
        context, lifecycle = self._acceptance.get_run_state(run_id)
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            row = conn.execute(
                "SELECT * FROM run_runtime WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ControllerError(f"run_id no inicializado: {run_id}")
            cnt_rows = conn.execute(
                """
                SELECT counter_type, MAX(count) AS max_cnt
                FROM stuck_counters
                WHERE run_id = ?
                GROUP BY counter_type
                """,
                (run_id,),
            ).fetchall()
        finally:
            conn.close()

        max_counts = {str(r["counter_type"]): int(r["max_cnt"]) for r in cnt_rows}
        counters = StuckCounters(
            exact=max_counts.get("EXACT", 0),
            family=max_counts.get("FAMILY", 0),
            policy_loop=max_counts.get("POLICY_LOOP", 0),
        )
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "snapshot_id": f"rt-{uuid.uuid4().hex[:12]}",
            "run_id": run_id,
            "attempt_id": context.attempt_id,
            "phase": str(row["phase"]),
            "stuck_reason": (
                None if row["stuck_reason"] is None else str(row["stuck_reason"])
            ),
            "plan_turns": int(row["plan_turns"]),
            "plan_tokens": int(row["plan_tokens"]),
            "build_turns": int(row["build_turns"]),
            "build_tokens": int(row["build_tokens"]),
            "verify_turns": int(row["verify_turns"]),
            "verify_tokens": int(row["verify_tokens"]),
            "total_dispatches": int(row["total_dispatches"]),
            "max_dispatches": int(row["max_dispatches"]),
            "verify_returns": lifecycle.verify_returns,
            "stuck_counters": json.loads(counters.model_dump_json()),
            "env_keys_observed": sorted(env_keys_observed or []),
            "captured_at": utc_now_z(),
        }
        sig_hex = sign_attestation(payload, self._private_key_hex)
        return RuntimeSnapshot.model_validate({**payload, "signature_hex": sig_hex})

    def export_reconciliation_record(
        self,
        *,
        run_id: str,
        call_id: str,
        observed_digest: str,
        decision: ReconciliationDecision,
    ) -> ReconciliationRecord:
        """Exporta y firma un ReconciliationRecord para T08 (O-01 / R-02 / R-03)."""
        context, _ = self._acceptance.get_run_state(run_id)
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            row = conn.execute(
                """
                SELECT base_digest, expected_target_digest
                FROM call_intentions
                WHERE call_id = ?
                """,
                (call_id,),
            ).fetchone()
        finally:
            conn.close()

        base_d = None if row is None else row["base_digest"]
        target_d = None if row is None else row["expected_target_digest"]
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "reconciliation_id": f"rec-{uuid.uuid4().hex[:12]}",
            "run_id": run_id,
            "attempt_id": context.attempt_id,
            "call_id": call_id,
            "base_digest": None if base_d is None else str(base_d),
            "expected_target_digest": None if target_d is None else str(target_d),
            "observed_digest": observed_digest,
            "outcome": decision.outcome,
            "allow_retry": decision.allow_retry,
            "requires_human_escalation": decision.requires_human_escalation,
            "reason": decision.reason,
            "reconciled_at": utc_now_z(),
        }
        sig_hex = sign_attestation(payload, self._private_key_hex)
        return ReconciliationRecord.model_validate(
            {**payload, "signature_hex": sig_hex}
        )

    def _build_signed_decision(
        self,
        *,
        context: RunContext,
        call_id: str,
        request_sha256: str,
        tool_name: str,
        tool_version: str,
        phase: PhaseName,
        decision: str,
        reason_code: str,
        decided_at: str,
        reservation: TokenReservation | None,
        stuck_counters: StuckCounters,
    ) -> ControllerDecision:
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "decision_id": f"dec-{uuid.uuid4()}",
            "run_id": context.run_id,
            "attempt_id": context.attempt_id,
            "call_id": call_id,
            "request_sha256": request_sha256,
            "tool_name": tool_name,
            "tool_version": tool_version,
            "phase": phase,
            "decision": decision,
            "reason_code": reason_code,
            "policy_sha256": self._policy.policy_sha256,
            "decided_at": decided_at,
            "reservation": (
                json.loads(reservation.model_dump_json())
                if reservation is not None
                else None
            ),
            "stuck_counters": json.loads(stuck_counters.model_dump_json()),
        }
        sig_hex = sign_attestation(payload, self._private_key_hex)
        return ControllerDecision.model_validate({**payload, "signature_hex": sig_hex})

    def _persist_intention_tx(
        self,
        *,
        conn: sqlite3.Connection,
        call_id: str,
        run_id: str,
        step_id: str,
        idempotency_key: str | None,
        phase: PhaseName,
        application_id: str,
        tool_name: str,
        tool_version: str,
        request_sha256: str,
        exact_fp: str,
        family_fp: str,
        decision: str,
        reason_code: str,
        base_digest: str | None,
        expected_target_digest: str | None,
        status: str,
        decided_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO call_intentions (
                call_id, run_id, step_id, idempotency_key, phase, application_id,
                tool_name, tool_version, request_sha256, exact_fingerprint,
                family_fingerprint, decision, reason_code, base_digest,
                expected_target_digest, status, decided_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                call_id,
                run_id,
                step_id,
                idempotency_key,
                phase,
                application_id,
                tool_name,
                tool_version,
                request_sha256,
                exact_fp,
                family_fp,
                decision,
                reason_code,
                base_digest,
                expected_target_digest,
                status,
                decided_at,
            ),
        )

    def _increment_counter_tx(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        counter_type: str,
        fingerprint: str,
    ) -> int:
        row = conn.execute(
            """
            SELECT count FROM stuck_counters
            WHERE run_id = ? AND counter_type = ? AND fingerprint = ?
            """,
            (run_id, counter_type, fingerprint),
        ).fetchone()
        new_count = 1 if row is None else int(row["count"]) + 1
        conn.execute(
            """
            INSERT INTO stuck_counters (run_id, counter_type, fingerprint, count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(run_id, counter_type, fingerprint)
            DO UPDATE SET count = excluded.count
            """,
            (run_id, counter_type, fingerprint, new_count),
        )
        return new_count

    def _read_stuck_snapshot(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        exact_fp: str,
        family_fp: str,
    ) -> StuckCounters:
        def _get(ctype: str, fp: str) -> int:
            r = conn.execute(
                """
                SELECT count FROM stuck_counters
                WHERE run_id = ? AND counter_type = ? AND fingerprint = ?
                """,
                (run_id, ctype, fp),
            ).fetchone()
            return 0 if r is None else int(r["count"])

        return StuckCounters(
            exact=_get("EXACT", exact_fp),
            family=_get("FAMILY", family_fp),
            policy_loop=_get("POLICY_LOOP", exact_fp),
        )

    def _append_audit_tx(
        self,
        *,
        conn: sqlite3.Connection,
        run_id: str,
        step_id: str | None,
        trace_id: str,
        actor: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        last = conn.execute(
            "SELECT sha256 FROM audit_events WHERE run_id = ? "
            "ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        prev_sha = EVENT_CHAIN_GENESIS if last is None else str(last["sha256"])
        created_at = utc_now_z()
        canonical_payload = canonical_json_bytes(payload).decode("utf-8")
        digest = chain_event_digest(
            prev_sha,
            {
                "run_id": run_id,
                "step_id": step_id,
                "trace_id": trace_id,
                "actor": actor,
                "event_type": event_type,
                "payload": json.loads(canonical_payload),
                "created_at": created_at,
            },
        )
        conn.execute(
            """
            INSERT INTO audit_events (
                run_id, step_id, trace_id, actor, event_type,
                payload_json, prev_sha256, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                step_id,
                trace_id,
                actor,
                event_type,
                canonical_payload,
                prev_sha,
                digest,
                created_at,
            ),
        )
