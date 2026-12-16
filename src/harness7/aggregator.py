from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from harness7.contracts import (
    CampaignReport,
    CoverageEntry,
    CriterionVerdict,
    ExecutionMode,
    IntegrityStatus,
    LevelDecision,
    SignerEntry,
    SignerRole,
    TrustPolicy,
    VerificationFailure,
    VerificationReport,
)
from harness7.crypto import parse_utc_z, sign_attestation, utc_now_z, verify_attestation


class AggregationError(ValueError):
    """Error al validar o combinar informes de una campaña."""


@dataclass(frozen=True)
class CatalogRequirementSpec:
    profile_id: str
    case_id: str
    criterion_id: str
    variant_id: str
    level: str  # "CORE" o "LIVE"
    required_trials: int = 1


class CampaignAggregator:
    """Combina VerificationReport/Failure autenticados y decide CORE/LIVE."""

    def __init__(
        self,
        *,
        aggregator_id: str,
        aggregator_sha256: str,
        aggregator_private_key_hex: str,
        trust_policy: TrustPolicy,
        trust_policy_sha256: str,
        catalog_sha256: str,
        harness_revision: str,
        catalog_specs: list[CatalogRequirementSpec],
    ) -> None:
        self._aggregator_id = aggregator_id
        self._aggregator_sha256 = aggregator_sha256
        self._private_key_hex = aggregator_private_key_hex
        self._trust_policy_sha256 = trust_policy_sha256
        self._catalog_sha256 = catalog_sha256
        self._harness_revision = harness_revision
        self._catalog_specs = catalog_specs
        self._verifier_signers: list[SignerEntry] = [
            s for s in trust_policy.signers if s.role == SignerRole.TRUSTED_VERIFIER
        ]

    def _verify_signed_report(
        self, model_obj: VerificationReport | VerificationFailure
    ) -> bool:
        raw = json.loads(model_obj.model_dump_json())
        sig_hex = raw.pop("signature_hex", "")
        return any(
            verify_attestation(raw, sig_hex, s.public_key_hex)
            for s in self._verifier_signers
        )

    def decide(
        self,
        *,
        campaign_id: str,
        required_core_profiles: list[str],
        reports: list[VerificationReport],
        failures: list[VerificationFailure] | None = None,
        evaluation_instant: str | None = None,
    ) -> CampaignReport:
        eval_ts = evaluation_instant or utc_now_z()
        parse_utc_z(eval_ts)
        failure_list = failures or []

        if not reports and not failure_list:
            raise AggregationError(
                "No se proporcionaron informes ni fallos para agregar"
            )

        for rep in reports:
            if not self._verify_signed_report(rep):
                raise AggregationError(
                    f"Firma inválida en VerificationReport {rep.report_id}"
                )
            if rep.campaign_id != campaign_id:
                raise AggregationError(
                    f"campaign_id distinto en informe {rep.report_id}"
                )
            if rep.catalog_sha256 != self._catalog_sha256:
                raise AggregationError(
                    f"catalog_sha256 distinto en informe {rep.report_id}"
                )
            if rep.trust_policy_sha256 != self._trust_policy_sha256:
                raise AggregationError(
                    f"trust_policy_sha256 distinto en informe {rep.report_id}"
                )

        for fail in failure_list:
            if not self._verify_signed_report(fail):
                raise AggregationError(
                    f"Firma inválida en VerificationFailure {fail.failure_id}"
                )
            if fail.campaign_id != campaign_id:
                raise AggregationError(
                    f"campaign_id distinto en fallo {fail.failure_id}"
                )

        has_invalid_integrity = any(
            r.integrity == IntegrityStatus.INVALID for r in reports
        )
        has_agent_failure = any(f.attributable_to_agent for f in failure_list)
        has_verifier_error = any(not f.attributable_to_agent for f in failure_list)

        present_profiles = {r.profile_id for r in reports}
        missing_core_profile = any(
            p not in present_profiles for p in required_core_profiles
        )

        # Indexar resultados verificados por
        # (profile_id, case_id, criterion_id, variant_id)
        by_key: dict[
            tuple[str, str, str, str], list[tuple[str, CriterionVerdict, ExecutionMode]]
        ] = {}
        for rep in reports:
            for item in rep.criteria:
                key = (
                    item.profile_id,
                    item.case_id,
                    item.criterion_id,
                    item.variant_id,
                )
                by_key.setdefault(key, []).append(
                    (rep.report_id, item.computed_verdict, rep.mode)
                )

        coverage_entries: list[CoverageEntry] = []
        core_has_fail = False
        core_incomplete = False
        live_has_fail = False
        live_incomplete = False
        live_has_real_inference = False

        for spec in self._catalog_specs:
            key = (spec.profile_id, spec.case_id, spec.criterion_id, spec.variant_id)
            observations = by_key.get(key, [])
            if spec.level == "LIVE":
                observations = [
                    obs
                    for obs in observations
                    if obs[2] in (ExecutionMode.LIVE_LOCAL, ExecutionMode.LIVE_REMOTE)
                ]

            rep_ids = [o[0] for o in observations]
            verdicts = [o[1] for o in observations]

            if CriterionVerdict.FAIL in verdicts:
                agg_verdict = CriterionVerdict.FAIL
            elif (
                len(verdicts) < spec.required_trials
                or CriterionVerdict.NO_EVIDENCE in verdicts
            ):
                agg_verdict = CriterionVerdict.NO_EVIDENCE
            elif all(v == CriterionVerdict.NOT_APPLICABLE for v in verdicts):
                agg_verdict = CriterionVerdict.NOT_APPLICABLE
            elif all(
                v in (CriterionVerdict.PASS, CriterionVerdict.NOT_APPLICABLE)
                for v in verdicts
            ):
                agg_verdict = CriterionVerdict.PASS
                if spec.level == "LIVE":
                    live_has_real_inference = True
            else:
                agg_verdict = CriterionVerdict.NO_EVIDENCE

            coverage_entries.append(
                CoverageEntry(
                    profile_id=spec.profile_id,
                    case_id=spec.case_id,
                    criterion_id=spec.criterion_id,
                    variant_id=spec.variant_id,
                    required_trials=spec.required_trials,
                    completed_trials=len(verdicts),
                    aggregate_verdict=agg_verdict,
                    report_ids=rep_ids,
                )
            )

            if spec.level == "CORE":
                if agg_verdict == CriterionVerdict.FAIL:
                    core_has_fail = True
                elif agg_verdict == CriterionVerdict.NO_EVIDENCE:
                    core_incomplete = True
            elif spec.level == "LIVE":
                if agg_verdict == CriterionVerdict.FAIL:
                    live_has_fail = True
                elif agg_verdict == CriterionVerdict.NO_EVIDENCE:
                    live_incomplete = True

        # Decisión CORE
        if has_invalid_integrity or has_agent_failure or core_has_fail:
            core_decision = LevelDecision.BLOCKED
        elif missing_core_profile or core_incomplete or has_verifier_error:
            core_decision = LevelDecision.INSUFFICIENT
        else:
            core_decision = LevelDecision.ACCEPTED

        # Decisión LIVE (siempre requiere CORE ACCEPTED)
        if core_decision == LevelDecision.BLOCKED or live_has_fail:
            live_decision = LevelDecision.BLOCKED
        elif (
            core_decision != LevelDecision.ACCEPTED
            or live_incomplete
            or not live_has_real_inference
        ):
            live_decision = LevelDecision.INSUFFICIENT
        else:
            live_decision = LevelDecision.ACCEPTED

        payload_without_sig: dict[str, Any] = {
            "schema_version": "1.0.0",
            "campaign_report_id": f"cr-{uuid.uuid4()}",
            "campaign_id": campaign_id,
            "harness_revision": self._harness_revision,
            "catalog_sha256": self._catalog_sha256,
            "trust_policy_sha256": self._trust_policy_sha256,
            "aggregator_id": self._aggregator_id,
            "aggregator_sha256": self._aggregator_sha256,
            "decided_at": eval_ts,
            "evaluation_instant": eval_ts,
            "required_profiles": sorted(required_core_profiles),
            "report_ids": [r.report_id for r in reports],
            "failure_ids": [f.failure_id for f in failure_list],
            "coverage": [json.loads(c.model_dump_json()) for c in coverage_entries],
            "core": core_decision.value,
            "live": live_decision.value,
        }
        sig_hex = sign_attestation(payload_without_sig, self._private_key_hex)
        return CampaignReport.model_validate(
            {**payload_without_sig, "signature_hex": sig_hex}
        )
