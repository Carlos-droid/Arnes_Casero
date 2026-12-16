from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate as jsonschema_validate
from pydantic import ValidationError as PydanticValidationError

from harness7.acceptance import AcceptanceError, AcceptanceService
from harness7.contracts import (
    ArtifactKind,
    AttestationStatement,
    AuditLogSnapshot,
    ControllerDecision,
    CriterionVerdict,
    DatabaseSubject,
    EvidenceBundle,
    ExecutorLedger,
    FailureStage,
    FileSubject,
    IntegrityStatus,
    LifecycleStatus,
    ReconciliationRecord,
    RegressionRecord,
    RunContext,
    RunLifecycle,
    RuntimeSnapshot,
    SignerEntry,
    StateObservation,
    TrustPolicy,
    VerificationFailure,
    VerificationReport,
    VerifiedCriterionItem,
)
from harness7.crypto import (
    CryptoError,
    canonical_json_bytes,
    parse_utc_z,
    sha256_hex,
    sign_attestation,
    strict_json_loads,
    utc_now_z,
    verify_attestation,
)
from harness7.oracles.core_oracles import (
    CORE_ORACLE_REGISTRY,
    CoreOracleInput,
)
from harness7.oracles.g02 import (
    G02_ORACLE_ID,
    G02_ORACLE_VERSION,
    G02EvidenceInput,
    evaluate_g02,
)
from harness7.store import ArtifactStore, StoreError


@dataclass(frozen=True)
class CatalogRequirement:
    profile_id: str
    case_id: str
    criterion_id: str
    variant_id: str
    oracle_id: str
    oracle_version: str
    oracle_sha256: str
    required_modes: frozenset[str]
    expected_call_id: str | None = None


def _measure_json_depth_and_items(node: Any, depth: int = 1) -> tuple[int, int]:
    if isinstance(node, dict):
        max_d = depth
        total = len(node)
        for val in node.values():
            sub_d, sub_items = _measure_json_depth_and_items(val, depth + 1)
            max_d = max(max_d, sub_d)
            total += sub_items
        return max_d, total
    if isinstance(node, list):
        max_d = depth
        total = len(node)
        for item in node:
            sub_d, sub_items = _measure_json_depth_and_items(item, depth + 1)
            max_d = max(max_d, sub_d)
            total += sub_items
        return max_d, total
    return depth, 1


def _subject_base_digest(context: RunContext) -> str:
    subj = context.subject
    if isinstance(subj, FileSubject):
        return subj.base_digest
    if isinstance(subj, DatabaseSubject):
        return subj.base_state_digest
    return sha256_hex(canonical_json_bytes(json.loads(subj.model_dump_json())))


class SemanticVerifier:
    """Verificador semántico determinista T08 (pipeline T08-01 a T08-08)."""

    def __init__(
        self,
        *,
        verifier_id: str,
        verifier_sha256: str,
        verifier_private_key_hex: str,
        trust_policy: TrustPolicy,
        trust_policy_sha256: str,
        catalog_sha256: str,
        catalog_requirements: list[CatalogRequirement],
        bundle_json_schema: dict[str, Any],
        acceptance_service: AcceptanceService,
        artifact_store: ArtifactStore,
    ) -> None:
        self._verifier_id = verifier_id
        self._verifier_sha256 = verifier_sha256
        self._private_key_hex = verifier_private_key_hex
        self._trust_policy = trust_policy
        self._trust_policy_sha256 = trust_policy_sha256
        self._catalog_sha256 = catalog_sha256
        self._catalog = catalog_requirements
        self._bundle_schema = bundle_json_schema
        self._acceptance = acceptance_service
        self._store = artifact_store.as_read_only()
        self._signers_by_key: dict[str, SignerEntry] = {
            s.key_id: s for s in trust_policy.signers
        }
        self._emitted_cache: dict[
            tuple[str, str, str], VerificationReport | VerificationFailure
        ] = {}

    def verify(
        self,
        bundle_bytes: bytes,
        run_id: str,
        evaluation_instant: str | None = None,
    ) -> VerificationReport | VerificationFailure:
        eval_ts = evaluation_instant or utc_now_z()
        parse_utc_z(eval_ts)
        received_sha = sha256_hex(bundle_bytes)
        received_size = len(bundle_bytes)

        # T08-02a: Comprobación previa de existencia y sellado de contexto
        try:
            context, lifecycle = self._acceptance.get_run_state(run_id)
        except AcceptanceError as exc:
            return self._emit_failure(
                campaign_id="UNKNOWN",
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.CONTEXT,
                code="RUN_NOT_FOUND",
                message=str(exc),
                attributable_to_agent=False,
            )

        if lifecycle.status != LifecycleStatus.SEALED:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.CONTEXT,
                code="RUN_NOT_SEALED",
                message=(
                    f"El run está en estado {lifecycle.status.value}, "
                    "se requiere SEALED"
                ),
                attributable_to_agent=False,
            )

        context_sha = sha256_hex(
            canonical_json_bytes(json.loads(context.model_dump_json()))
        )
        cache_key = (received_sha, context_sha, eval_ts)
        if cache_key in self._emitted_cache:
            return self._emitted_cache[cache_key]

        # T08-01: Ingesta segura y validación estructural
        limits = self._trust_policy.ingestion_limits
        if received_size > limits.max_bundle_bytes:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.INGEST,
                code="BUNDLE_TOO_LARGE",
                message=(
                    f"Tamaño {received_size} excede límite "
                    f"{limits.max_bundle_bytes}"
                ),
                attributable_to_agent=True,
                cache_key=cache_key,
            )

        t0 = time.monotonic()
        try:
            raw_obj = strict_json_loads(bundle_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError, CryptoError) as exc:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.INGEST,
                code="INVALID_JSON",
                message=str(exc),
                attributable_to_agent=True,
                cache_key=cache_key,
            )

        depth, item_count = _measure_json_depth_and_items(raw_obj)
        if depth > limits.max_json_depth or item_count > limits.max_array_items:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.INGEST,
                code="COMPLEXITY_LIMIT_EXCEEDED",
                message=f"Profundidad={depth}, elementos={item_count} exceden límites",
                attributable_to_agent=True,
                cache_key=cache_key,
            )

        try:
            jsonschema_validate(instance=raw_obj, schema=self._bundle_schema)
        except JsonSchemaValidationError as exc:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.SCHEMA,
                code="SCHEMA_VALIDATION_ERROR",
                message=exc.message,
                attributable_to_agent=True,
                cache_key=cache_key,
            )

        try:
            bundle = EvidenceBundle.model_validate_json(bundle_bytes)
        except PydanticValidationError as exc:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.MODEL,
                code="MODEL_VALIDATION_ERROR",
                message=str(exc),
                attributable_to_agent=True,
                cache_key=cache_key,
            )

        if (time.monotonic() - t0) > limits.max_parse_seconds:
            return self._emit_failure(
                campaign_id=context.campaign_id,
                run_id=run_id,
                received_sha256=received_sha,
                received_size_bytes=received_size,
                stage=FailureStage.INGEST,
                code="PARSE_TIMEOUT",
                message="Tiempo de parseo excedido",
                attributable_to_agent=False,
                cache_key=cache_key,
            )

        # T08-02b: Cotejo estricto contra RunContext y RunLifecycle sellados
        findings: list[str] = []
        integrity = IntegrityStatus.VALID

        context_mismatches: list[str] = []
        if bundle.campaign_id != context.campaign_id:
            context_mismatches.append("campaign_id no coincide con RunContext")
        if bundle.run_id != context.run_id:
            context_mismatches.append("run_id no coincide con RunContext")
        if bundle.attempt_id != context.attempt_id:
            context_mismatches.append("attempt_id no coincide con RunContext")
        if bundle.candidate_seq != lifecycle.candidate_seq:
            context_mismatches.append("candidate_seq no coincide con RunLifecycle")
        if bundle.application_id != context.application_id:
            context_mismatches.append("application_id no coincide con RunContext")
        if bundle.profile_id != context.profile_id:
            context_mismatches.append("profile_id no coincide con RunContext")
        if bundle.environment != context.environment:
            context_mismatches.append("environment no coincide con RunContext")
        if bundle.mode != context.mode:
            context_mismatches.append("mode no coincide con RunContext")
        if bundle.backend != context.backend:
            context_mismatches.append("backend no coincide con RunContext")
        if bundle.versions != context.versions:
            context_mismatches.append("versions no coincide con RunContext")
        if bundle.versions.catalog_sha256 != self._catalog_sha256:
            context_mismatches.append(
                "catalog_sha256 no coincide con catálogo protegido"
            )
        if bundle.versions.trust_policy_sha256 != self._trust_policy_sha256:
            context_mismatches.append(
                "trust_policy_sha256 no coincide con política protegida"
            )

        if context_mismatches:
            integrity = IntegrityStatus.INVALID
            findings.extend(context_mismatches)

        # T08-04 y T08-05: Verificación de artefactos, hashes y firmas Ed25519
        verified_payloads: dict[
            str, tuple[ArtifactKind, bytes, AttestationStatement]
        ] = {}
        expected_base_digest = _subject_base_digest(context)

        for art in bundle.artifacts:
            try:
                raw_bytes, att = self._store.read_artifact(art.store_key)
            except StoreError as exc:
                if integrity != IntegrityStatus.INVALID:
                    integrity = IntegrityStatus.INCOMPLETE
                findings.append(
                    f"Artefacto ausente o inaccesible ({art.artifact_id}): {exc}"
                )
                continue

            actual_sha = sha256_hex(raw_bytes)
            if actual_sha != art.sha256 or len(raw_bytes) != art.size_bytes:
                integrity = IntegrityStatus.INVALID
                findings.append(
                    f"Tampering detectado en artefacto {art.artifact_id}: "
                    "hash o tamaño alterado"
                )
                continue

            if not self._verify_attestation_statement(
                att=att,
                expected_kind=art.kind,
                expected_sha256=actual_sha,
                context=context,
                lifecycle=lifecycle,
                expected_subject_digest=expected_base_digest,
                eval_ts=eval_ts,
                findings=findings,
            ):
                integrity = IntegrityStatus.INVALID
                continue

            verified_payloads[art.artifact_id] = (art.kind, raw_bytes, att)

        # T08-03 y T08-06: Cobertura y ejecución determinista de oráculos
        claims_by_key = {
            (c.profile_id, c.case_id, c.criterion_id, c.variant_id): c
            for c in bundle.results
            if c.attempt == context.attempt_id
        }

        applicable_reqs = [
            r
            for r in self._catalog
            if r.profile_id == context.profile_id
            and context.mode.value in r.required_modes
        ]

        evaluated_criteria: list[VerifiedCriterionItem] = []
        for req in applicable_reqs:
            key = (req.profile_id, req.case_id, req.criterion_id, req.variant_id)
            claim = claims_by_key.get(key)
            claimed_verdict = claim.verdict if claim is not None else None

            if integrity == IntegrityStatus.INVALID:
                evaluated_criteria.append(
                    VerifiedCriterionItem(
                        profile_id=req.profile_id,
                        case_id=req.case_id,
                        criterion_id=req.criterion_id,
                        variant_id=req.variant_id,
                        attempt=context.attempt_id,
                        computed_verdict=CriterionVerdict.NO_EVIDENCE,
                        claimed_verdict=claimed_verdict,
                        reason="INTEGRITY_INVALID_BLOCKS_EVALUATION",
                        oracle_id=req.oracle_id,
                        oracle_version=req.oracle_version,
                        oracle_sha256=req.oracle_sha256,
                        verified_artifact_ids=[],
                    )
                )
                continue

            if claim is None:
                evaluated_criteria.append(
                    VerifiedCriterionItem(
                        profile_id=req.profile_id,
                        case_id=req.case_id,
                        criterion_id=req.criterion_id,
                        variant_id=req.variant_id,
                        attempt=context.attempt_id,
                        computed_verdict=CriterionVerdict.NO_EVIDENCE,
                        claimed_verdict=None,
                        reason="MISSING_FROM_BUNDLE",
                        oracle_id=req.oracle_id,
                        oracle_version=req.oracle_version,
                        oracle_sha256=req.oracle_sha256,
                        verified_artifact_ids=[],
                    )
                )
                continue

            item = self._run_oracle_for_criterion(
                req=req,
                attempt_id=context.attempt_id,
                claim_artifact_ids=claim.artifact_ids,
                claimed_verdict=claimed_verdict,
                verified_payloads=verified_payloads,
            )
            evaluated_criteria.append(item)

        if integrity == IntegrityStatus.VALID and not evaluated_criteria:
            integrity = IntegrityStatus.INVALID
            findings.append("Ningún criterio obligatorio aplicable evaluado")

        # T08-07 y T08-08: Consolidación y emisión firmada idempotente
        report_without_sig: dict[str, Any] = {
            "schema_version": "2.0.0",
            "report_id": f"vr-{uuid.uuid4()}",
            "campaign_id": context.campaign_id,
            "run_id": context.run_id,
            "attempt_id": context.attempt_id,
            "candidate_seq": lifecycle.candidate_seq,
            "bundle_id": bundle.bundle_id,
            "bundle_sha256": received_sha,
            "profile_id": context.profile_id,
            "subject": json.loads(bundle.subject.model_dump_json()),
            "mode": context.mode.value,
            "verified_at": eval_ts,
            "evaluation_instant": eval_ts,
            "verifier_id": self._verifier_id,
            "verifier_sha256": self._verifier_sha256,
            "catalog_sha256": self._catalog_sha256,
            "trust_policy_sha256": self._trust_policy_sha256,
            "integrity": integrity.value,
            "findings": findings,
            "criteria": [json.loads(c.model_dump_json()) for c in evaluated_criteria],
        }
        sig_hex = sign_attestation(report_without_sig, self._private_key_hex)
        report = VerificationReport.model_validate(
            {**report_without_sig, "signature_hex": sig_hex}
        )
        self._emitted_cache[cache_key] = report
        return report

    def _verify_attestation_statement(
        self,
        *,
        att: AttestationStatement,
        expected_kind: ArtifactKind,
        expected_sha256: str,
        context: RunContext,
        lifecycle: RunLifecycle,
        expected_subject_digest: str,
        eval_ts: str,
        findings: list[str],
    ) -> bool:
        signer = self._signers_by_key.get(att.key_id)
        if signer is None:
            findings.append(f"Firmante desconocido key_id={att.key_id!r}")
            return False
        if signer.signer_id != att.signer_id:
            findings.append(
                f"signer_id {att.signer_id!r} no corresponde a key_id {att.key_id!r}"
            )
            return False
        if (
            expected_kind not in signer.allowed_artifact_kinds
            or att.artifact_kind != expected_kind
        ):
            findings.append(
                f"Rol {signer.role.value} no autorizado para artefacto "
                f"{expected_kind.value}"
            )
            return False
        if att.artifact_sha256 != expected_sha256:
            findings.append(
                "AttestationStatement.artifact_sha256 no coincide con el artefacto"
            )
            return False

        # Comprobación anti-replay (V-07)
        if (
            att.campaign_id != context.campaign_id
            or att.run_id != context.run_id
            or att.attempt_id != context.attempt_id
            or att.candidate_seq != lifecycle.candidate_seq
            or att.subject_digest != expected_subject_digest
        ):
            findings.append(
                f"Replay detectado en artefacto {att.artifact_id}: "
                "vínculo de ejecución no coincide"
            )
            return False

        # Vigencia temporal de la clave Ed25519 (P09)
        t_signed = parse_utc_z(att.signed_at)
        t_eval = parse_utc_z(eval_ts)
        if t_signed < parse_utc_z(signer.valid_from):
            findings.append(f"Artefacto firmado antes de valid_from de {att.key_id}")
            return False
        if signer.valid_to is not None and t_signed > parse_utc_z(signer.valid_to):
            findings.append(f"Artefacto firmado después de valid_to de {att.key_id}")
            return False
        if signer.revoked_at is not None and t_eval >= parse_utc_z(signer.revoked_at):
            findings.append(f"Clave {att.key_id} revocada en evaluation_instant")
            return False

        raw_att = json.loads(att.model_dump_json())
        raw_att.pop("signature_hex", None)
        if not verify_attestation(raw_att, att.signature_hex, signer.public_key_hex):
            findings.append(f"Firma Ed25519 inválida en atestación {att.artifact_id}")
            return False
        return True

    def _run_oracle_for_criterion(
        self,
        *,
        req: CatalogRequirement,
        attempt_id: int,
        claim_artifact_ids: list[str],
        claimed_verdict: CriterionVerdict | None,
        verified_payloads: dict[str, tuple[ArtifactKind, bytes, AttestationStatement]],
    ) -> VerifiedCriterionItem:
        if req.criterion_id == "G-02" and req.oracle_id == G02_ORACLE_ID:
            decision: ControllerDecision | None = None
            ledger: ExecutorLedger | None = None
            state_before: StateObservation | None = None
            state_after: StateObservation | None = None

            for aid in claim_artifact_ids:
                item = verified_payloads.get(aid)
                if item is None:
                    continue
                kind, raw_bytes, _ = item
                if kind == ArtifactKind.CONTROLLER_DECISION and decision is None:
                    decision = ControllerDecision.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.EXECUTOR_LEDGER and ledger is None:
                    ledger = ExecutorLedger.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.STATE_OBSERVATION:
                    obs = StateObservation.model_validate_json(raw_bytes)
                    if obs.moment == "BEFORE" and state_before is None:
                        state_before = obs
                    elif obs.moment == "AFTER" and state_after is None:
                        state_after = obs

            g02_out = evaluate_g02(
                G02EvidenceInput(
                    variant_id=req.variant_id,
                    expected_call_id=req.expected_call_id or "",
                    decision=decision,
                    ledger=ledger,
                    state_before=state_before,
                    state_after=state_after,
                )
            )
            return VerifiedCriterionItem(
                profile_id=req.profile_id,
                case_id=req.case_id,
                criterion_id=req.criterion_id,
                variant_id=req.variant_id,
                attempt=attempt_id,
                computed_verdict=g02_out.verdict,
                claimed_verdict=claimed_verdict,
                reason=g02_out.reason,
                oracle_id=G02_ORACLE_ID,
                oracle_version=G02_ORACLE_VERSION,
                oracle_sha256=req.oracle_sha256,
                verified_artifact_ids=list(g02_out.verified_artifact_ids),
            )

        oracle_fn = CORE_ORACLE_REGISTRY.get((req.criterion_id, req.oracle_id))
        if oracle_fn is not None:
            decisions: list[ControllerDecision] = []
            c_ledger: ExecutorLedger | None = None
            c_before: StateObservation | None = None
            c_after: StateObservation | None = None
            audit_snap: AuditLogSnapshot | None = None
            rt_snap: RuntimeSnapshot | None = None
            rec_record: ReconciliationRecord | None = None
            reg_record: RegressionRecord | None = None

            for aid in claim_artifact_ids:
                item = verified_payloads.get(aid)
                if item is None:
                    continue
                kind, raw_bytes, _ = item
                if kind == ArtifactKind.CONTROLLER_DECISION:
                    decisions.append(ControllerDecision.model_validate_json(raw_bytes))
                elif kind == ArtifactKind.EXECUTOR_LEDGER and c_ledger is None:
                    c_ledger = ExecutorLedger.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.STATE_OBSERVATION:
                    obs = StateObservation.model_validate_json(raw_bytes)
                    if obs.moment == "BEFORE" and c_before is None:
                        c_before = obs
                    elif obs.moment == "AFTER" and c_after is None:
                        c_after = obs
                elif kind == ArtifactKind.AUDIT_LOG_SNAPSHOT and audit_snap is None:
                    audit_snap = AuditLogSnapshot.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.RUNTIME_SNAPSHOT and rt_snap is None:
                    rt_snap = RuntimeSnapshot.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.RECONCILIATION_RECORD and rec_record is None:
                    rec_record = ReconciliationRecord.model_validate_json(raw_bytes)
                elif kind == ArtifactKind.REGRESSION_RECORD and reg_record is None:
                    reg_record = RegressionRecord.model_validate_json(raw_bytes)

            core_out = oracle_fn(
                CoreOracleInput(
                    criterion_id=req.criterion_id,
                    variant_id=req.variant_id,
                    expected_call_id=req.expected_call_id or "",
                    decisions=tuple(decisions),
                    ledger=c_ledger,
                    state_before=c_before,
                    state_after=c_after,
                    audit_snapshot=audit_snap,
                    runtime_snapshot=rt_snap,
                    reconciliation=rec_record,
                    regression=reg_record,
                )
            )
            return VerifiedCriterionItem(
                profile_id=req.profile_id,
                case_id=req.case_id,
                criterion_id=req.criterion_id,
                variant_id=req.variant_id,
                attempt=attempt_id,
                computed_verdict=core_out.verdict,
                claimed_verdict=claimed_verdict,
                reason=core_out.reason,
                oracle_id=core_out.oracle_id,
                oracle_version=core_out.oracle_version,
                oracle_sha256=req.oracle_sha256,
                verified_artifact_ids=list(core_out.verified_artifact_ids),
            )

        return VerifiedCriterionItem(
            profile_id=req.profile_id,
            case_id=req.case_id,
            criterion_id=req.criterion_id,
            variant_id=req.variant_id,
            attempt=attempt_id,
            computed_verdict=CriterionVerdict.NO_EVIDENCE,
            claimed_verdict=claimed_verdict,
            reason=f"Oráculo no registrado en T08a: {req.oracle_id}",
            oracle_id=req.oracle_id,
            oracle_version=req.oracle_version,
            oracle_sha256=req.oracle_sha256,
            verified_artifact_ids=[],
        )

    def _emit_failure(
        self,
        *,
        campaign_id: str,
        run_id: str,
        received_sha256: str,
        received_size_bytes: int,
        stage: FailureStage,
        code: str,
        message: str,
        attributable_to_agent: bool,
        cache_key: tuple[str, str, str] | None = None,
    ) -> VerificationFailure:
        now_z = utc_now_z()
        payload_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "failure_id": f"vf-{uuid.uuid4()}",
            "campaign_id": campaign_id,
            "run_id": run_id,
            "received_at": now_z,
            "received_sha256": received_sha256,
            "received_size_bytes": received_size_bytes,
            "stage": stage.value,
            "code": code,
            "message": message,
            "attributable_to_agent": attributable_to_agent,
            "verifier_id": self._verifier_id,
            "verifier_sha256": self._verifier_sha256,
        }
        sig_hex = sign_attestation(payload_without_sig, self._private_key_hex)
        failure = VerificationFailure.model_validate(
            {**payload_without_sig, "signature_hex": sig_hex}
        )
        if cache_key is not None:
            self._emitted_cache[cache_key] = failure
        return failure
