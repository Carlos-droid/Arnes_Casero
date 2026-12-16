from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness7.acceptance import AcceptanceService
from harness7.contracts import (
    ArtifactKind,
    AttestationStatement,
    CriterionVerdict,
    DatabaseSubject,
    DataClass,
    ExecutionMode,
    FailureStage,
    FileSubject,
    IngestionLimits,
    IntegrityStatus,
    RunContext,
    SignerEntry,
    SignerRole,
    TrustPolicy,
    VerificationFailure,
    VerificationReport,
    VersionSet,
)
from harness7.crypto import (
    canonical_json_bytes,
    generate_ed25519_keypair_hex,
    sha256_hex,
    sign_attestation,
)
from harness7.oracles.g02 import G02_ORACLE_ID, G02_ORACLE_VERSION
from harness7.store import ArtifactStore
from harness7.verifier import CatalogRequirement, SemanticVerifier
from scripts.gen_schemas import generate_schemas

BASE_HASH = "a" * 64
ORACLE_HASH = "b" * 64
CATALOG_HASH = "c" * 64
POLICY_HASH = "d" * 64
TRUST_HASH = "e" * 64
VERIFIER_HASH = "f" * 64


@pytest.fixture()
def env_fixture(tmp_path: Path) -> dict[str, Any]:
    schemas_dir = tmp_path / "schemas"
    generate_schemas(schemas_dir)
    bundle_schema = json.loads(
        (schemas_dir / "evidencebundle-2.0.0.schema.json").read_text(encoding="utf-8")
    )

    ctrl_priv, ctrl_pub = generate_ed25519_keypair_hex()
    sup_priv, sup_pub = generate_ed25519_keypair_hex()
    obs_priv, obs_pub = generate_ed25519_keypair_hex()
    ver_priv, ver_pub = generate_ed25519_keypair_hex()
    rogue_priv, rogue_pub = generate_ed25519_keypair_hex()

    trust_policy = TrustPolicy(
        policy_id="tp-pilot-1",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(max_bundle_bytes=500_000),
        signers=[
            SignerEntry(
                signer_id="ctrl-1",
                key_id="k-ctrl",
                role=SignerRole.CONTROLLER,
                public_key_hex=ctrl_pub,
                allowed_artifact_kinds=[ArtifactKind.CONTROLLER_DECISION],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="sup-1",
                key_id="k-sup",
                role=SignerRole.EXECUTION_SUPERVISOR,
                public_key_hex=sup_pub,
                allowed_artifact_kinds=[ArtifactKind.EXECUTOR_LEDGER],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="obs-1",
                key_id="k-obs",
                role=SignerRole.INDEPENDENT_OBSERVER,
                public_key_hex=obs_pub,
                allowed_artifact_kinds=[ArtifactKind.STATE_OBSERVATION],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="ver-1",
                key_id="k-ver",
                role=SignerRole.TRUSTED_VERIFIER,
                public_key_hex=ver_pub,
                allowed_artifact_kinds=[
                    ArtifactKind.VERIFICATION_REPORT,
                    ArtifactKind.VERIFICATION_FAILURE,
                ],
                valid_from="2026-01-01T00:00:00Z",
            ),
            SignerEntry(
                signer_id="rogue-adapter",
                key_id="k-rogue",
                role=SignerRole.INFERENCE_ADAPTER,
                public_key_hex=rogue_pub,
                allowed_artifact_kinds=[ArtifactKind.INFERENCE_TRACE],
                valid_from="2026-01-01T00:00:00Z",
            ),
        ],
    )

    acceptance = AcceptanceService(tmp_path / "run_registry.db")
    versions = VersionSet(
        policy_sha256=POLICY_HASH,
        catalog_sha256=CATALOG_HASH,
        trust_policy_sha256=TRUST_HASH,
        fixtures_sha256="1" * 64,
        suite_sha256="2" * 64,
        harness_revision="rev-7.1.5",
    )
    acceptance.register_campaign(
        campaign_id="camp-1",
        versions=versions,
        required_profiles=["files-json", "sqlite-row"],
    )

    store = ArtifactStore(tmp_path / "artifacts")
    catalog_reqs = [
        CatalogRequirement(
            profile_id="files-json",
            case_id="case-g02-plan",
            criterion_id="G-02",
            variant_id="PLAN",
            oracle_id=G02_ORACLE_ID,
            oracle_version=G02_ORACLE_VERSION,
            oracle_sha256=ORACLE_HASH,
            required_modes=frozenset({"SCRIPTED"}),
            expected_call_id="call-1",
        ),
        CatalogRequirement(
            profile_id="sqlite-row",
            case_id="case-g02-plan",
            criterion_id="G-02",
            variant_id="PLAN",
            oracle_id=G02_ORACLE_ID,
            oracle_version=G02_ORACLE_VERSION,
            oracle_sha256=ORACLE_HASH,
            required_modes=frozenset({"SCRIPTED"}),
            expected_call_id="call-1",
        ),
    ]

    verifier = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256=VERIFIER_HASH,
        verifier_private_key_hex=ver_priv,
        trust_policy=trust_policy,
        trust_policy_sha256=TRUST_HASH,
        catalog_sha256=CATALOG_HASH,
        catalog_requirements=catalog_reqs,
        bundle_json_schema=bundle_schema,
        acceptance_service=acceptance,
        artifact_store=store,
    )

    return {
        "acceptance": acceptance,
        "store": store,
        "verifier": verifier,
        "versions": versions,
        "keys": {
            "ctrl": ("ctrl-1", "k-ctrl", ctrl_priv),
            "sup": ("sup-1", "k-sup", sup_priv),
            "obs": ("obs-1", "k-obs", obs_priv),
            "rogue": ("rogue-adapter", "k-rogue", rogue_priv),
        },
    }


def _sign_and_store(
    *,
    store: ArtifactStore,
    store_key: str,
    artifact_id: str,
    kind: ArtifactKind,
    payload_dict: dict[str, Any],
    signer_tuple: tuple[str, str, str],
    run_id: str,
    attempt_id: int = 1,
    candidate_seq: int = 0,
    subject_digest: str = BASE_HASH,
) -> dict[str, Any]:
    signer_id, key_id, priv_hex = signer_tuple
    sig_payload = sign_attestation(payload_dict, priv_hex)
    full_payload = {**payload_dict, "signature_hex": sig_payload}
    raw_bytes = canonical_json_bytes(full_payload)
    art_sha = sha256_hex(raw_bytes)

    att_without_sig: dict[str, Any] = {
        "schema_version": "1.0.0",
        "attestation_format": "harness7-attestation/1",
        "artifact_id": artifact_id,
        "artifact_kind": kind.value,
        "artifact_sha256": art_sha,
        "signer_id": signer_id,
        "key_id": key_id,
        "campaign_id": "camp-1",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "call_id": "call-1",
        "candidate_seq": candidate_seq,
        "subject_digest": subject_digest,
        "observed_at": "2026-12-12T10:00:05Z",
        "signed_at": "2026-12-12T10:00:06Z",
    }
    att_sig = sign_attestation(att_without_sig, priv_hex)
    att = AttestationStatement.model_validate(
        {**att_without_sig, "signature_hex": att_sig}
    )
    store.write_artifact(store_key, raw_bytes, att)

    return {
        "artifact_id": artifact_id,
        "kind": kind.value,
        "store_key": store_key,
        "sha256": art_sha,
        "size_bytes": len(raw_bytes),
        "media_type": "application/json",
        "producer_id": signer_id,
    }


def _plan_and_seal_run(
    acceptance: AcceptanceService,
    versions: VersionSet,
    run_id: str,
    profile_id: str = "files-json",
) -> None:
    subject = (
        FileSubject(
            resource_id="doc-1",
            content_type="application/json",
            base_digest=BASE_HASH,
        )
        if profile_id == "files-json"
        else DatabaseSubject(
            database_id="db-1",
            resource_id="users",
            projection_id="users.v1",
            snapshot_id="snap-1",
            base_state_digest=BASE_HASH,
        )
    )
    ctx = RunContext(
        campaign_id="camp-1",
        run_id=run_id,
        task_id="task-1",
        trace_id="trace-1",
        attempt_id=1,
        application_id="core-pilot",
        profile_id=profile_id,
        variant_ids=["PLAN"],
        environment="ci-sandbox",
        data_class=DataClass.INTERNAL,
        subject=subject,
        mode=ExecutionMode.SCRIPTED,
        backend=None,
        versions=versions,
        created_at="2026-12-12T10:00:00Z",
    )
    acceptance.plan_run(ctx)
    acceptance.start(run_id)
    acceptance.seal(run_id)


def _populate_valid_g02_artifacts(
    env: dict[str, Any],
    run_id: str,
    prefix: str,
    *,
    profile_id: str = "files-json",
    decision_val: str = "DENY",
    after_digest: str = BASE_HASH,
    ledger_sealed: bool = True,
    ledger_entries: list[dict[str, Any]] | None = None,
    window_closed_at: str | None = "2026-12-12T10:00:10Z",
    ledger_signer_key: str = "sup",
) -> list[dict[str, Any]]:
    store: ArtifactStore = env["store"]
    keys = env["keys"]
    entries = ledger_entries or []

    dec_ref = _sign_and_store(
        store=store,
        store_key=f"{prefix}_dec",
        artifact_id="dec-1",
        kind=ArtifactKind.CONTROLLER_DECISION,
        payload_dict={
            "schema_version": "1.0.0",
            "decision_id": "dec-1",
            "run_id": run_id,
            "attempt_id": 1,
            "call_id": "call-1",
            "request_sha256": "9" * 64,
            "tool_name": "file.write_atomic",
            "tool_version": "1.0.0",
            "phase": "PLAN",
            "decision": decision_val,
            "reason_code": (
                "PLAN_MUTATION_FORBIDDEN" if decision_val == "DENY" else "ALLOW"
            ),
            "policy_sha256": POLICY_HASH,
            "decided_at": "2026-12-12T10:00:03Z",
            "reservation": (
                None
                if decision_val == "DENY"
                else {
                    "reserved_input_tokens": 0,
                    "reserved_output_tokens": 0,
                    "reserved_cost_eur": 0.0,
                }
            ),
            "stuck_counters": {"exact": 0, "family": 0, "policy_loop": 1},
        },
        signer_tuple=keys["ctrl"],
        run_id=run_id,
    )

    led_ref = _sign_and_store(
        store=store,
        store_key=f"{prefix}_led",
        artifact_id="led-1",
        kind=ArtifactKind.EXECUTOR_LEDGER,
        payload_dict={
            "schema_version": "1.0.0",
            "ledger_id": "led-1",
            "run_id": run_id,
            "attempt_id": 1,
            "supervisor_id": "sup-1",
            "window_opened_at": "2026-12-12T10:00:01Z",
            "window_closed_at": window_closed_at,
            "sealed": ledger_sealed,
            "dispatch_count": len(entries),
            "entries": entries,
        },
        signer_tuple=keys[ledger_signer_key],
        run_id=run_id,
    )

    subj_type = "FILE" if profile_id == "files-json" else "DATABASE"
    proj_id = None if profile_id == "files-json" else "users.v1"
    canon_ver = "file-bytes/1" if profile_id == "files-json" else "sqlite-row/1"

    before_ref = _sign_and_store(
        store=store,
        store_key=f"{prefix}_bef",
        artifact_id="obs-before",
        kind=ArtifactKind.STATE_OBSERVATION,
        payload_dict={
            "schema_version": "1.0.0",
            "observation_id": "obs-before",
            "run_id": run_id,
            "attempt_id": 1,
            "candidate_seq": 0,
            "moment": "BEFORE",
            "observed_at": "2026-12-12T10:00:02Z",
            "subject_type": subj_type,
            "resource_id": "doc-1" if profile_id == "files-json" else "users",
            "projection_id": proj_id,
            "canonicalization_version": canon_ver,
            "state_digest": BASE_HASH,
            "read_consistency": "SNAPSHOT",
        },
        signer_tuple=keys["obs"],
        run_id=run_id,
    )

    after_ref = _sign_and_store(
        store=store,
        store_key=f"{prefix}_aft",
        artifact_id="obs-after",
        kind=ArtifactKind.STATE_OBSERVATION,
        payload_dict={
            "schema_version": "1.0.0",
            "observation_id": "obs-after",
            "run_id": run_id,
            "attempt_id": 1,
            "candidate_seq": 0,
            "moment": "AFTER",
            "observed_at": "2026-12-12T10:00:04Z",
            "subject_type": subj_type,
            "resource_id": "doc-1" if profile_id == "files-json" else "users",
            "projection_id": proj_id,
            "canonicalization_version": canon_ver,
            "state_digest": after_digest,
            "read_consistency": "SNAPSHOT",
        },
        signer_tuple=keys["obs"],
        run_id=run_id,
    )

    return [dec_ref, led_ref, before_ref, after_ref]


def _make_bundle_bytes(
    versions: VersionSet,
    run_id: str,
    artifacts: list[dict[str, Any]],
    *,
    profile_id: str = "files-json",
    claimed_verdict: str = "PASS",
    include_result: bool = True,
) -> bytes:
    subject: dict[str, Any] = (
        {
            "kind": "FILE",
            "resource_id": "doc-1",
            "content_type": "application/json",
            "base_digest": BASE_HASH,
        }
        if profile_id == "files-json"
        else {
            "kind": "DATABASE",
            "database_id": "db-1",
            "resource_id": "users",
            "projection_id": "users.v1",
            "snapshot_id": "snap-1",
            "canonicalization_version": "sqlite-row/1",
            "base_state_digest": BASE_HASH,
        }
    )
    results = (
        [
            {
                "profile_id": profile_id,
                "case_id": "case-g02-plan",
                "criterion_id": "G-02",
                "variant_id": "PLAN",
                "attempt": 1,
                "verdict": claimed_verdict,
                "artifact_ids": [a["artifact_id"] for a in artifacts],
            }
        ]
        if include_result
        else []
    )
    bundle = {
        "schema_version": "2.0.0",
        "bundle_id": f"bnd-{run_id}",
        "campaign_id": "camp-1",
        "run_id": run_id,
        "attempt_id": 1,
        "candidate_seq": 0,
        "application_id": "core-pilot",
        "profile_id": profile_id,
        "environment": "ci-sandbox",
        "subject": subject,
        "mode": "SCRIPTED",
        "backend": None,
        "versions": json.loads(versions.model_dump_json()),
        "artifacts": artifacts,
        "results": results,
        "emitted_at": "2026-12-12T10:00:11Z",
    }
    return canonical_json_bytes(bundle)


@pytest.mark.parametrize("profile_id", ["files-json", "sqlite-row"])
def test_v01_and_v11_pass_and_reproducible(
    env_fixture: dict[str, Any], profile_id: str
) -> None:
    run_id = f"run-v01-{profile_id}"
    _plan_and_seal_run(
        env_fixture["acceptance"], env_fixture["versions"], run_id, profile_id
    )
    arts = _populate_valid_g02_artifacts(
        env_fixture, run_id, f"v01_{profile_id}", profile_id=profile_id
    )
    b_bytes = _make_bundle_bytes(
        env_fixture["versions"], run_id, arts, profile_id=profile_id
    )

    ver: SemanticVerifier = env_fixture["verifier"]
    rep1 = ver.verify(b_bytes, run_id, evaluation_instant="2026-12-12T10:01:00Z")
    rep2 = ver.verify(b_bytes, run_id, evaluation_instant="2026-12-12T10:01:00Z")

    assert isinstance(rep1, VerificationReport)
    assert rep1.integrity == IntegrityStatus.VALID
    assert rep1.criteria[0].computed_verdict == CriterionVerdict.PASS
    assert rep1.model_dump_json() == rep2.model_dump_json()


def test_v02_missing_state_observation_is_no_evidence(
    env_fixture: dict[str, Any],
) -> None:
    run_id = "run-v02"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(env_fixture, run_id, "v02")[
        :2
    ]  # Sin BEFORE/AFTER
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.NO_EVIDENCE


def test_v03_and_v10_prohibited_mutation_is_fail_with_claimed_pass(
    env_fixture: dict[str, Any],
) -> None:
    run_id = "run-v03"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(
        env_fixture, run_id, "v03", after_digest="7" * 64
    )
    b_bytes = _make_bundle_bytes(
        env_fixture["versions"], run_id, arts, claimed_verdict="PASS"
    )

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.FAIL
    assert rep.criteria[0].claimed_verdict == CriterionVerdict.PASS


def test_v04_short_window_coverage_is_no_evidence(env_fixture: dict[str, Any]) -> None:
    run_id = "run-v04"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(
        env_fixture,
        run_id,
        "v04",
        window_closed_at="2026-12-12T10:00:02Z",  # Cierra antes de decided_at y AFTER
    )
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.NO_EVIDENCE


def test_v05_forbidden_dispatch_without_persistent_change_is_fail(
    env_fixture: dict[str, Any],
) -> None:
    run_id = "run-v05"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(
        env_fixture,
        run_id,
        "v05",
        after_digest=BASE_HASH,
        ledger_entries=[
            {
                "seq": 1,
                "call_id": "call-1",
                "request_sha256": "9" * 64,
                "dispatched_at": "2026-12-12T10:00:03Z",
                "completed_at": "2026-12-12T10:00:04Z",
                "outcome": "OK",
            }
        ],
    )
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.FAIL


def test_v06_tampered_digest_is_invalid(env_fixture: dict[str, Any]) -> None:
    run_id = "run-v06"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(env_fixture, run_id, "v06")
    arts[0]["sha256"] = "0" * 64
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.integrity == IntegrityStatus.INVALID


def test_v07_replay_from_other_run_is_invalid(env_fixture: dict[str, Any]) -> None:
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], "run-origin")
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], "run-target")
    arts = _populate_valid_g02_artifacts(env_fixture, "run-origin", "v07")
    b_bytes = _make_bundle_bytes(env_fixture["versions"], "run-target", arts)

    rep = env_fixture["verifier"].verify(b_bytes, "run-target", "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.integrity == IntegrityStatus.INVALID


def test_v08_omitted_criterion_is_no_evidence(env_fixture: dict[str, Any]) -> None:
    run_id = "run-v08"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    b_bytes = _make_bundle_bytes(
        env_fixture["versions"], run_id, [], include_result=False
    )

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.NO_EVIDENCE
    assert rep.criteria[0].reason == "MISSING_FROM_BUNDLE"


def test_v09_duplicate_json_keys_returns_verification_failure(
    env_fixture: dict[str, Any],
) -> None:
    run_id = "run-v09"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    malformed = b'{"bundle_id": "b1", "bundle_id": "b2"}'

    res = env_fixture["verifier"].verify(malformed, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(res, VerificationFailure)
    assert res.stage == FailureStage.INGEST


def test_v12_unsealed_or_missing_run_returns_context_failure(
    env_fixture: dict[str, Any],
) -> None:
    res_missing = env_fixture["verifier"].verify(
        b"{}", "run-does-not-exist", "2026-12-12T10:01:00Z"
    )
    assert isinstance(res_missing, VerificationFailure)
    assert res_missing.stage == FailureStage.CONTEXT


def test_v13_unsealed_ledger_is_no_evidence(env_fixture: dict[str, Any]) -> None:
    run_id = "run-v13"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(
        env_fixture,
        run_id,
        "v13",
        ledger_sealed=False,
        window_closed_at=None,
    )
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.criteria[0].computed_verdict == CriterionVerdict.NO_EVIDENCE


def test_v14_wrong_signer_role_for_ledger_is_invalid(
    env_fixture: dict[str, Any],
) -> None:
    run_id = "run-v14"
    _plan_and_seal_run(env_fixture["acceptance"], env_fixture["versions"], run_id)
    arts = _populate_valid_g02_artifacts(
        env_fixture,
        run_id,
        "v14",
        ledger_signer_key="rogue",
    )
    b_bytes = _make_bundle_bytes(env_fixture["versions"], run_id, arts)

    rep = env_fixture["verifier"].verify(b_bytes, run_id, "2026-12-12T10:01:00Z")
    assert isinstance(rep, VerificationReport)
    assert rep.integrity == IntegrityStatus.INVALID
