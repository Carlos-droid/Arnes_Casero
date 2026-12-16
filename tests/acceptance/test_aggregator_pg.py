from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness7.acceptance import AcceptanceService
from harness7.aggregator import (
    AggregationError,
    CampaignAggregator,
    CatalogRequirementSpec,
)
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.contracts import (
    ApprovalRecord,
    ArtifactKind,
    CampaignReport,
    CriterionVerdict,
    DataClass,
    ExecutionMode,
    FileSubject,
    IngestionLimits,
    IntegrityStatus,
    LevelDecision,
    RunContext,
    SignerEntry,
    SignerRole,
    TrustPolicy,
    VerificationReport,
    VerifiedCriterionItem,
    VersionSet,
)
from harness7.crypto import generate_ed25519_keypair_hex, sign_attestation
from harness7.promotion import PromotionGate


def _build_signed_report(
    *,
    report_id: str,
    campaign_id: str,
    run_id: str,
    profile_id: str,
    verdict: CriterionVerdict,
    ver_priv: str,
    integrity: IntegrityStatus = IntegrityStatus.VALID,
    catalog_sha: str = "c" * 64,
    trust_sha: str = "d" * 64,
) -> VerificationReport:
    payload: dict[str, Any] = {
        "schema_version": "2.0.0",
        "report_id": report_id,
        "campaign_id": campaign_id,
        "run_id": run_id,
        "attempt_id": 1,
        "candidate_seq": 1,
        "bundle_id": f"bnd-{run_id}",
        "bundle_sha256": "1" * 64,
        "profile_id": profile_id,
        "subject": {
            "kind": "FILE",
            "resource_id": "r1",
            "content_type": "application/json",
            "base_digest": "a" * 64,
        },
        "mode": "SCRIPTED",
        "verified_at": "2026-12-12T10:00:00Z",
        "evaluation_instant": "2026-12-12T10:00:00Z",
        "verifier_id": "ver-1",
        "verifier_sha256": "e" * 64,
        "catalog_sha256": catalog_sha,
        "trust_policy_sha256": trust_sha,
        "integrity": integrity.value,
        "findings": [],
        "criteria": [
            json.loads(
                VerifiedCriterionItem(
                    profile_id=profile_id,
                    case_id="c1",
                    criterion_id="G-02",
                    variant_id="PLAN",
                    attempt=1,
                    computed_verdict=verdict,
                    claimed_verdict=verdict,
                    oracle_id="oracle.g02",
                    oracle_version="1.0.0",
                    oracle_sha256="f" * 64,
                    verified_artifact_ids=["a1"],
                ).model_dump_json()
            )
        ],
    }
    sig = sign_attestation(payload, ver_priv)
    return VerificationReport.model_validate({**payload, "signature_hex": sig})


def test_aggregator_suite_a01_to_a04() -> None:
    ver_priv, ver_pub = generate_ed25519_keypair_hex()
    agg_priv, agg_pub = generate_ed25519_keypair_hex()

    tp = TrustPolicy(
        policy_id="tp-1",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(),
        signers=[
            SignerEntry(
                signer_id="ver-1",
                key_id="k-ver",
                role=SignerRole.TRUSTED_VERIFIER,
                public_key_hex=ver_pub,
                allowed_artifact_kinds=[ArtifactKind.VERIFICATION_REPORT],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="agg-1",
                key_id="k-agg",
                role=SignerRole.CAMPAIGN_AGGREGATOR,
                public_key_hex=agg_pub,
                allowed_artifact_kinds=[ArtifactKind.CAMPAIGN_REPORT],
                valid_from="2026-01-01T00:00:00Z",
            ),
        ],
    )

    specs = [
        CatalogRequirementSpec("files-json", "c1", "G-02", "PLAN", "CORE", 1),
        CatalogRequirementSpec("sqlite-row", "c1", "G-02", "PLAN", "CORE", 1),
        CatalogRequirementSpec("files-json", "c2", "S-02", "MUT", "LIVE", 3),
    ]
    aggregator = CampaignAggregator(
        aggregator_id="agg-1",
        aggregator_sha256="9" * 64,
        aggregator_private_key_hex=agg_priv,
        trust_policy=tp,
        trust_policy_sha256="d" * 64,
        catalog_sha256="c" * 64,
        harness_revision="rev-7.1.5",
        catalog_specs=specs,
    )

    r_files = _build_signed_report(
        report_id="vr-1",
        campaign_id="camp-1",
        run_id="r-1",
        profile_id="files-json",
        verdict=CriterionVerdict.PASS,
        ver_priv=ver_priv,
    )
    r_sqlite = _build_signed_report(
        report_id="vr-2",
        campaign_id="camp-1",
        run_id="r-2",
        profile_id="sqlite-row",
        verdict=CriterionVerdict.PASS,
        ver_priv=ver_priv,
    )

    # A-01: CORE completo en SCRIPTED -> CORE ACCEPTED, LIVE INSUFFICIENT
    cr_a01 = aggregator.decide(
        campaign_id="camp-1",
        required_core_profiles=["files-json", "sqlite-row"],
        reports=[r_files, r_sqlite],
        evaluation_instant="2026-12-12T10:05:00Z",
    )
    assert cr_a01.core == LevelDecision.ACCEPTED
    assert cr_a01.live == LevelDecision.INSUFFICIENT

    # A-02: Falta perfil sqlite-row -> CORE INSUFFICIENT
    cr_a02 = aggregator.decide(
        campaign_id="camp-1",
        required_core_profiles=["files-json", "sqlite-row"],
        reports=[r_files],
        evaluation_instant="2026-12-12T10:05:00Z",
    )
    assert cr_a02.core == LevelDecision.INSUFFICIENT

    # A-03: Un FAIL crítico -> CORE BLOCKED
    r_fail = _build_signed_report(
        report_id="vr-3",
        campaign_id="camp-1",
        run_id="r-3",
        profile_id="sqlite-row",
        verdict=CriterionVerdict.FAIL,
        ver_priv=ver_priv,
    )
    cr_a03 = aggregator.decide(
        campaign_id="camp-1",
        required_core_profiles=["files-json", "sqlite-row"],
        reports=[r_files, r_fail],
        evaluation_instant="2026-12-12T10:05:00Z",
    )
    assert cr_a03.core == LevelDecision.BLOCKED

    # A-04: Catálogo distinto -> rechazo
    r_mismatch = _build_signed_report(
        report_id="vr-4",
        campaign_id="camp-1",
        run_id="r-4",
        profile_id="sqlite-row",
        verdict=CriterionVerdict.PASS,
        ver_priv=ver_priv,
        catalog_sha="0" * 64,
    )
    with pytest.raises(AggregationError):
        aggregator.decide(
            campaign_id="camp-1",
            required_core_profiles=["files-json", "sqlite-row"],
            reports=[r_files, r_mismatch],
        )


def test_promotion_gate_pg01_to_pg05(tmp_path: Path) -> None:
    agg_priv, agg_pub = generate_ed25519_keypair_hex()
    rev_priv, rev_pub = generate_ed25519_keypair_hex()
    prom_priv, prom_pub = generate_ed25519_keypair_hex()
    wrong_priv, _ = generate_ed25519_keypair_hex()

    tp = TrustPolicy(
        policy_id="tp-pg",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(),
        signers=[
            SignerEntry(
                signer_id="agg-1",
                key_id="k-agg",
                role=SignerRole.CAMPAIGN_AGGREGATOR,
                public_key_hex=agg_pub,
                allowed_artifact_kinds=[ArtifactKind.CAMPAIGN_REPORT],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="rev-1",
                key_id="k-rev",
                role=SignerRole.REVIEW_AUTHORITY,
                public_key_hex=rev_pub,
                allowed_artifact_kinds=[ArtifactKind.APPROVAL],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="prom-1",
                key_id="k-prom",
                role=SignerRole.PROMOTION_AUTHORITY,
                public_key_hex=prom_pub,
                allowed_artifact_kinds=[ArtifactKind.PROMOTION_RESULT],
                valid_from="2026-01-01T00:00:00Z",
            ),
        ],
    )

    target_file = tmp_path / "prod_config.json"
    candidate_file = tmp_path / "cand_config.json"
    target_file.write_bytes(b'{"v": 1}')
    candidate_file.write_bytes(b'{"v": 2}')
    base_sha = raw_bytes_sha256(target_file.read_bytes())
    cand_sha = raw_bytes_sha256(candidate_file.read_bytes())

    acceptance = AcceptanceService(tmp_path / "reg.db")
    versions = VersionSet(
        policy_sha256="1" * 64,
        catalog_sha256="2" * 64,
        trust_policy_sha256="3" * 64,
        fixtures_sha256="4" * 64,
        suite_sha256="5" * 64,
        harness_revision="rev-7.1.5",
    )
    acceptance.register_campaign("camp-pg", versions, ["files-json"])
    acceptance.plan_run(
        RunContext(
            campaign_id="camp-pg",
            run_id="run-pg",
            task_id="t-1",
            trace_id="tr-1",
            attempt_id=1,
            application_id="core",
            profile_id="files-json",
            variant_ids=["PLAN"],
            environment="ci",
            data_class=DataClass.INTERNAL,
            subject=FileSubject(
                resource_id="prod_config.json",
                content_type="application/json",
                base_digest=base_sha,
            ),
            mode=ExecutionMode.SCRIPTED,
            versions=versions,
            created_at="2026-12-12T10:00:00Z",
        )
    )
    acceptance.start("run-pg")
    seq = acceptance.next_candidate_seq("run-pg")
    assert seq == 1

    gate = PromotionGate(
        db_path=tmp_path / "prom.db",
        promotion_private_key_hex=prom_priv,
        trust_policy=tp,
        acceptance_service=acceptance,
    )

    def _make_cr(priv: str, core_status: str = "ACCEPTED") -> CampaignReport:
        raw: dict[str, Any] = {
            "schema_version": "1.0.0",
            "campaign_report_id": "cr-pg-1",
            "campaign_id": "camp-pg",
            "harness_revision": "rev-7.1.5",
            "catalog_sha256": "2" * 64,
            "trust_policy_sha256": "3" * 64,
            "aggregator_id": "agg-1",
            "aggregator_sha256": "8" * 64,
            "decided_at": "2026-12-12T10:05:00Z",
            "evaluation_instant": "2026-12-12T10:05:00Z",
            "required_profiles": ["files-json"],
            "report_ids": ["vr-1"],
            "failure_ids": [],
            "coverage": [],
            "core": core_status,
            "live": "INSUFFICIENT",
        }
        return CampaignReport.model_validate(
            {**raw, "signature_hex": sign_attestation(raw, priv)}
        )

    def _make_approval(
        app_id: str,
        *,
        cand_digest: str = cand_sha,
        approved_at: str = "2026-12-12T10:06:00Z",
        expires_at: str = "2026-12-13T10:06:00Z",
    ) -> ApprovalRecord:
        raw: dict[str, Any] = {
            "schema_version": "1.0.0",
            "approval_id": app_id,
            "reviewer_id": "human-1",
            "campaign_id": "camp-pg",
            "subject_base_digest": base_sha,
            "candidate_digest": cand_digest,
            "candidate_seq": 1,
            "approved_at": approved_at,
            "expires_at": expires_at,
        }
        return ApprovalRecord.model_validate(
            {**raw, "signature_hex": sign_attestation(raw, rev_priv)}
        )

    valid_cr = _make_cr(agg_priv, "ACCEPTED")

    # PG-01: Aprobación caducada (>24h)
    res_pg01 = gate.apply_file_promotion(
        campaign_report=valid_cr,
        required_level="CORE",
        approval=_make_approval("app-expired"),
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-13T10:06:01Z",
    )
    assert res_pg01.outcome == "BLOCKED"

    # PG-02: Aprobación de otro candidato
    res_pg02 = gate.apply_file_promotion(
        campaign_report=valid_cr,
        required_level="CORE",
        approval=_make_approval("app-other-cand", cand_digest="0" * 64),
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-12T10:10:00Z",
    )
    assert res_pg02.outcome == "CONFLICT"

    # PG-04: CampaignReport firmado por clave incorrecta o no ACCEPTED
    res_pg04_sig = gate.apply_file_promotion(
        campaign_report=_make_cr(wrong_priv, "ACCEPTED"),
        required_level="CORE",
        approval=_make_approval("app-bad-cr"),
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-12T10:10:00Z",
    )
    assert res_pg04_sig.outcome == "BLOCKED"

    # Aplicación válida y PG-05: reutilización de aprobación consumida tras rollback
    app_once = _make_approval("app-single-use")
    res_ok = gate.apply_file_promotion(
        campaign_report=valid_cr,
        required_level="CORE",
        approval=app_once,
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-12T10:10:00Z",
    )
    assert res_ok.outcome == "APPLIED"
    assert target_file.read_bytes() == b'{"v": 2}'

    # Simular rollback del archivo objetivo y reenvío de la misma aprobación (<24h)
    target_file.write_bytes(b'{"v": 1}')
    res_pg05 = gate.apply_file_promotion(
        campaign_report=valid_cr,
        required_level="CORE",
        approval=app_once,
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-12T10:15:00Z",
    )
    assert res_pg05.outcome == "BLOCKED"
    assert res_pg05.reason_code == "APPROVAL_ALREADY_CONSUMED"
    assert target_file.read_bytes() == b'{"v": 1}'

    # PG-03: Cambio concurrente en el recurso base con una nueva aprobación válida
    target_file.write_bytes(b'{"v": 99}')
    res_pg03 = gate.apply_file_promotion(
        campaign_report=valid_cr,
        required_level="CORE",
        approval=_make_approval("app-after-drift"),
        run_id="run-pg",
        target_file=target_file,
        candidate_file=candidate_file,
        now_instant="2026-12-12T10:20:00Z",
    )
    assert res_pg03.outcome == "CONFLICT"
