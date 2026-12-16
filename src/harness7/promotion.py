from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from harness7.acceptance import AcceptanceService
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.contracts import (
    ApprovalRecord,
    CampaignReport,
    LevelDecision,
    PromotionResult,
    SignerEntry,
    SignerRole,
    TrustPolicy,
)
from harness7.crypto import parse_utc_z, sign_attestation, utc_now_z, verify_attestation
from harness7.store import connect_sqlite

PROMOTION_DDL = """
CREATE TABLE IF NOT EXISTS consumed_approvals (
    approval_id TEXT PRIMARY KEY,
    campaign_report_id TEXT NOT NULL,
    candidate_ref TEXT NOT NULL,
    candidate_seq INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('APPLYING', 'APPLIED', 'FAILED_CONFLICT', 'UNKNOWN_EFFECT')
    ),
    consumed_at TEXT NOT NULL,
    finished_at TEXT,
    promotion_result_json TEXT
);
"""


class PromotionError(ValueError):
    """Error de validación o precondición en la puerta de promoción."""


class PromotionGate:
    """
    Autoridad de promoción (sección 8.2):
    Verifica CampaignReport firmado, ApprovalRecord vigente y no consumido,
    estado vigente del recurso base/candidato y aplica con WAC + CAS.
    """

    def __init__(
        self,
        *,
        db_path: Path,
        promotion_private_key_hex: str,
        trust_policy: TrustPolicy,
        acceptance_service: AcceptanceService,
    ) -> None:
        self._db_path = db_path
        self._private_key_hex = promotion_private_key_hex
        self._acceptance = acceptance_service
        self._agg_signers: list[SignerEntry] = [
            s for s in trust_policy.signers if s.role == SignerRole.CAMPAIGN_AGGREGATOR
        ]
        self._rev_signers: list[SignerEntry] = [
            s for s in trust_policy.signers if s.role == SignerRole.REVIEW_AUTHORITY
        ]
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.executescript(PROMOTION_DDL)
        finally:
            conn.close()

    def _verify_sig(
        self, obj: CampaignReport | ApprovalRecord, signers: list[SignerEntry]
    ) -> bool:
        raw = json.loads(obj.model_dump_json())
        sig_hex = raw.pop("signature_hex", "")
        return any(verify_attestation(raw, sig_hex, s.public_key_hex) for s in signers)

    def apply_file_promotion(
        self,
        *,
        campaign_report: CampaignReport,
        required_level: Literal["CORE", "LIVE"],
        approval: ApprovalRecord,
        run_id: str,
        target_file: Path,
        candidate_file: Path,
        now_instant: str | None = None,
    ) -> PromotionResult:
        def _atomic_file_cas() -> bool:
            if not target_file.is_file() or not candidate_file.is_file():
                return False
            current_base_sha = raw_bytes_sha256(target_file.read_bytes())
            cand_bytes = candidate_file.read_bytes()
            current_cand_sha = raw_bytes_sha256(cand_bytes)
            if (
                current_base_sha != approval.subject_base_digest
                or current_cand_sha != approval.candidate_digest
            ):
                return False
            tmp = target_file.with_name(f".{target_file.name}.promote.{os.getpid()}")
            with tmp.open("wb") as fh:
                fh.write(cand_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target_file)
            if sys.platform != "win32":
                dir_fd = os.open(str(target_file.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            return True

        return self._apply_with_cas(
            campaign_report=campaign_report,
            required_level=required_level,
            approval=approval,
            run_id=run_id,
            candidate_ref=str(candidate_file),
            cas_callback=_atomic_file_cas,
            now_instant=now_instant,
        )

    def _apply_with_cas(
        self,
        *,
        campaign_report: CampaignReport,
        required_level: Literal["CORE", "LIVE"],
        approval: ApprovalRecord,
        run_id: str,
        candidate_ref: str,
        cas_callback: Callable[[], bool],
        now_instant: str | None = None,
    ) -> PromotionResult:
        now_z = now_instant or utc_now_z()
        t_now = parse_utc_z(now_z)

        # 1. Verificar CampaignReport
        if not self._verify_sig(campaign_report, self._agg_signers):
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "INVALID_CAMPAIGN_REPORT_SIGNATURE",
                now_z,
            )

        level_val = (
            campaign_report.core if required_level == "CORE" else campaign_report.live
        )
        if level_val != LevelDecision.ACCEPTED:
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                f"CAMPAIGN_LEVEL_{level_val.value}",
                now_z,
            )

        # 2. Verificar ApprovalRecord, vigencia 24h y último candidate_seq
        if not self._verify_sig(approval, self._rev_signers):
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "INVALID_APPROVAL_SIGNATURE",
                now_z,
            )

        if approval.campaign_id != campaign_report.campaign_id:
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "APPROVAL_CAMPAIGN_MISMATCH",
                now_z,
            )

        if t_now < parse_utc_z(approval.approved_at) or t_now > parse_utc_z(
            approval.expires_at
        ):
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "APPROVAL_EXPIRED_OR_NOT_YET_VALID",
                now_z,
            )

        _, lifecycle = self._acceptance.get_run_state(run_id)
        if approval.candidate_seq != lifecycle.candidate_seq:
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "STALE_CANDIDATE_SEQ",
                now_z,
            )

        # 3. Transacción 1 (Write-Ahead Consumption): quemar approval_id antes de mutar
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO consumed_approvals (
                        approval_id, campaign_report_id, candidate_ref,
                        candidate_seq, status, consumed_at
                    ) VALUES (?, ?, ?, ?, 'APPLYING', ?)
                    """,
                    (
                        approval.approval_id,
                        campaign_report.campaign_report_id,
                        candidate_ref,
                        approval.candidate_seq,
                        now_z,
                    ),
                )
        except sqlite3.IntegrityError:
            return self._emit_result(
                campaign_report.campaign_report_id,
                approval.approval_id,
                approval.candidate_seq,
                "BLOCKED",
                "APPROVAL_ALREADY_CONSUMED",
                now_z,
            )
        finally:
            conn.close()

        # 4. Precondición atómica (CAS) sobre el recurso objetivo
        cas_ok = cas_callback()
        outcome: Literal["APPLIED", "BLOCKED", "CONFLICT"] = (
            "APPLIED" if cas_ok else "CONFLICT"
        )
        reason = (
            "PROMOTED_ATOMICALLY"
            if cas_ok
            else "PRECONDITION_CONFLICT_REVERIFY_REQUIRED"
        )
        db_status = "APPLIED" if cas_ok else "FAILED_CONFLICT"

        result = self._emit_result(
            campaign_report.campaign_report_id,
            approval.approval_id,
            approval.candidate_seq,
            outcome,
            reason,
            now_z,
        )

        # 5. Transacción 2: registrar estado final del consumo
        conn2 = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn2:
                conn2.execute(
                    """
                    UPDATE consumed_approvals
                    SET status = ?, finished_at = ?, promotion_result_json = ?
                    WHERE approval_id = ?
                    """,
                    (
                        db_status,
                        utc_now_z(),
                        result.model_dump_json(),
                        approval.approval_id,
                    ),
                )
        finally:
            conn2.close()

        return result

    def _emit_result(
        self,
        campaign_report_id: str,
        approval_id: str,
        candidate_seq: int,
        outcome: Literal["APPLIED", "BLOCKED", "CONFLICT"],
        reason_code: str,
        decided_at: str,
    ) -> PromotionResult:
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "promotion_id": f"prom-{uuid.uuid4()}",
            "campaign_report_id": campaign_report_id,
            "approval_id": approval_id,
            "candidate_seq": candidate_seq,
            "outcome": outcome,
            "reason_code": reason_code,
            "decided_at": decided_at,
        }
        sig_hex = sign_attestation(payload, self._private_key_hex)
        return PromotionResult.model_validate({**payload, "signature_hex": sig_hex})
