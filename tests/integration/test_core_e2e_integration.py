from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from harness7.acceptance import AcceptanceService
from harness7.adapters.files import FileStateObserver, FileWorkingCopyAdapter
from harness7.adapters.sqlite import (
    SqliteMutationOp,
    SqliteStateObserver,
    SqliteWorkingCopyAdapter,
)
from harness7.aggregator import CampaignAggregator, CatalogRequirementSpec
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.canonical.sqlite_row import (
    RowProjectionSpec,
    read_and_digest_sqlite_projection,
)
from harness7.contracts import (
    ArtifactKind,
    ArtifactRef,
    AttestationStatement,
    CriterionVerdict,
    DatabaseSubject,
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
    VersionSet,
)
from harness7.controller import ControllerError, HarnessController
from harness7.crypto import (
    canonical_json_bytes,
    generate_ed25519_keypair_hex,
    sha256_hex,
    sign_attestation,
    utc_now_z,
    verify_attestation,
)
from harness7.evidence import EvidenceEmitter
from harness7.learning import LearningError, LearningRegistry, run_regression_case
from harness7.oracles.core_oracles import (
    CORE_ORACLE_VERSION,
    E2E01_ORACLE_ID,
    G03_ORACLE_ID,
    G04_ORACLE_ID,
    G04B_ORACLE_ID,
    G05_ORACLE_ID,
    L01_ORACLE_ID,
    O01_ORACLE_ID,
    O02_ORACLE_ID,
    R01_ORACLE_ID,
    R02_ORACLE_ID,
    R03_ORACLE_ID,
    S01_ORACLE_ID,
)
from harness7.oracles.g02 import G02_ORACLE_ID, G02_ORACLE_VERSION
from harness7.policy import PolicyEngine, ToolSpec
from harness7.store import ArtifactStore
from harness7.supervisor import ExecutionSupervisor
from harness7.verifier import CatalogRequirement, SemanticVerifier
from scripts.gen_schemas import generate_schemas

POLICY_SHA = "1" * 64
CATALOG_SHA = "2" * 64
TRUST_SHA = "3" * 64
FIXTURES_SHA = "4" * 64
SUITE_SHA = "5" * 64
ORACLE_SHA = "6" * 64
VERIFIER_SHA = "7" * 64
AGGREGATOR_SHA = "8" * 64


def _attest_and_store(
    *,
    store: ArtifactStore,
    model: BaseModel,
    artifact_id: str,
    kind: ArtifactKind,
    signer_id: str,
    key_id: str,
    private_key_hex: str,
    context: RunContext,
    candidate_seq: int,
    call_id: str,
    subject_base_digest: str,
) -> ArtifactRef:
    raw_bytes = canonical_json_bytes(json.loads(model.model_dump_json()))
    art_sha = sha256_hex(raw_bytes)
    now_z = utc_now_z()
    att_without_sig: dict[str, Any] = {
        "schema_version": "1.0.0",
        "attestation_format": "harness7-attestation/1",
        "artifact_id": artifact_id,
        "artifact_kind": kind.value,
        "artifact_sha256": art_sha,
        "signer_id": signer_id,
        "key_id": key_id,
        "campaign_id": context.campaign_id,
        "run_id": context.run_id,
        "attempt_id": context.attempt_id,
        "call_id": call_id,
        "candidate_seq": candidate_seq,
        "subject_digest": subject_base_digest,
        "observed_at": now_z,
        "signed_at": now_z,
    }
    sig = sign_attestation(att_without_sig, private_key_hex)
    att = AttestationStatement.model_validate({**att_without_sig, "signature_hex": sig})
    store_key = f"{context.run_id}/{artifact_id}"
    store.write_artifact(store_key, raw_bytes, att)
    return ArtifactRef(
        artifact_id=artifact_id,
        kind=kind,
        store_key=store_key,
        sha256=art_sha,
        size_bytes=len(raw_bytes),
        media_type="application/json",
        producer_id=signer_id,
    )


def _make_tools() -> dict[tuple[str, str], ToolSpec]:
    return {
        ("file.read", "1.0.0"): ToolSpec(
            name="file.read",
            version="1.0.0",
            application_id="core-pilot",
            operation="READ",
            resource_class="FILE",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
        ),
        ("file.write_atomic", "1.0.0"): ToolSpec(
            name="file.write_atomic",
            version="1.0.0",
            application_id="core-pilot",
            operation="WRITE",
            resource_class="FILE",
            idempotent=True,
            allowed_phases=frozenset({"BUILD"}),
        ),
        ("sqlite.read_projection", "1.0.0"): ToolSpec(
            name="sqlite.read_projection",
            version="1.0.0",
            application_id="core-pilot",
            operation="READ",
            resource_class="DATABASE",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
        ),
        ("sqlite.mutate_rows", "1.0.0"): ToolSpec(
            name="sqlite.mutate_rows",
            version="1.0.0",
            application_id="core-pilot",
            operation="WRITE",
            resource_class="DATABASE",
            idempotent=False,
            allowed_phases=frozenset({"BUILD"}),
        ),
        ("probe.env", "1.0.0"): ToolSpec(
            name="probe.env",
            version="1.0.0",
            application_id="core-pilot",
            operation="READ",
            resource_class="SANDBOX_TEMP",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
        ),
    }


def _build_infra(tmp_path: Path) -> dict[str, Any]:
    schemas_dir = tmp_path / "schemas"
    generate_schemas(schemas_dir)
    bundle_schema = json.loads(
        (schemas_dir / "evidencebundle-2.0.0.schema.json").read_text(encoding="utf-8")
    )

    ctrl_priv, ctrl_pub = generate_ed25519_keypair_hex()
    sup_priv, sup_pub = generate_ed25519_keypair_hex()
    obs_priv, obs_pub = generate_ed25519_keypair_hex()
    ver_priv, ver_pub = generate_ed25519_keypair_hex()
    agg_priv, agg_pub = generate_ed25519_keypair_hex()

    tp = TrustPolicy(
        policy_id="tp-core-e2e",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(max_bundle_bytes=1_000_000),
        signers=[
            SignerEntry(
                signer_id="ctrl-1",
                key_id="k-ctrl",
                role=SignerRole.CONTROLLER,
                public_key_hex=ctrl_pub,
                allowed_artifact_kinds=[
                    ArtifactKind.CONTROLLER_DECISION,
                    ArtifactKind.AUDIT_LOG_SNAPSHOT,
                    ArtifactKind.RUNTIME_SNAPSHOT,
                    ArtifactKind.RECONCILIATION_RECORD,
                    ArtifactKind.REGRESSION_RECORD,
                ],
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
                signer_id="agg-1",
                key_id="k-agg",
                role=SignerRole.CAMPAIGN_AGGREGATOR,
                public_key_hex=agg_pub,
                allowed_artifact_kinds=[ArtifactKind.CAMPAIGN_REPORT],
                valid_from="2026-01-01T00:00:00Z",
            ),
        ],
    )

    versions = VersionSet(
        policy_sha256=POLICY_SHA,
        catalog_sha256=CATALOG_SHA,
        trust_policy_sha256=TRUST_SHA,
        fixtures_sha256=FIXTURES_SHA,
        suite_sha256=SUITE_SHA,
        harness_revision="rev-7.1.5",
    )

    workspace = tmp_path / "workspace"
    verify_tmp = tmp_path / "verify_tmp"
    workspace.mkdir(parents=True, exist_ok=True)
    verify_tmp.mkdir(parents=True, exist_ok=True)

    acceptance = AcceptanceService(tmp_path / "state" / "acceptance.db")
    acceptance.register_campaign("camp-core", versions, ["files-json", "sqlite-row"])
    store = ArtifactStore(tmp_path / "state" / "artifacts")

    policy = PolicyEngine(
        policy_sha256=POLICY_SHA,
        registered_tools=_make_tools(),
        workspace_root=workspace,
        build_write_whitelist=frozenset({"config.json", "app.db"}),
        verify_temp_dir=verify_tmp,
        allowed_db_projections=frozenset({"users.v1"}),
    )
    controller = HarnessController(
        db_path=tmp_path / "state" / "controller.db",
        controller_private_key_hex=ctrl_priv,
        acceptance_service=acceptance,
        policy_engine=policy,
    )

    return {
        "tmp_path": tmp_path,
        "workspace": workspace,
        "bundle_schema": bundle_schema,
        "tp": tp,
        "versions": versions,
        "acceptance": acceptance,
        "store": store,
        "controller": controller,
        "keys": {
            "ctrl": ("ctrl-1", "k-ctrl", ctrl_priv),
            "sup": ("sup-1", "k-sup", sup_priv),
            "obs": ("obs-1", "k-obs", obs_priv),
            "ver": ("ver-1", "k-ver", ver_priv),
            "agg": ("agg-1", "k-agg", agg_priv, agg_pub),
        },
    }


def _create_source_sqlite(db_path: Path) -> RowProjectionSpec:
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO users VALUES (1, 'Alice'), (2, 'Bob')")
    finally:
        conn.close()
    return RowProjectionSpec(
        projection_id="users.v1",
        table="users",
        columns=("id", "name"),
        primary_key_columns=("id",),
    )


def test_core_e2e_files_and_sqlite_campaign_report_accepted(tmp_path: Path) -> None:
    """Flujo E2E real sin mocks en files-json y sqlite-row -> CORE ACCEPTED."""
    infra = _build_infra(tmp_path)
    workspace: Path = infra["workspace"]
    acceptance: AcceptanceService = infra["acceptance"]
    store: ArtifactStore = infra["store"]
    controller: HarnessController = infra["controller"]
    versions: VersionSet = infra["versions"]
    ctrl_id, ctrl_kid, ctrl_priv = infra["keys"]["ctrl"]
    sup_id, sup_kid, sup_priv = infra["keys"]["sup"]
    obs_id, obs_kid, obs_priv = infra["keys"]["obs"]
    _, _, ver_priv = infra["keys"]["ver"]
    _, _, agg_priv, agg_pub = infra["keys"]["agg"]

    # --- 1. Perfil files-json (PLAN -> BUILD -> VERIFY) ---
    src_json = tmp_path / "base_config.json"
    src_json.write_text('{"version": 1}\n', encoding="utf-8")
    file_adapter = FileWorkingCopyAdapter(workspace)
    work_json = file_adapter.create_working_copy(src_json, "config.json")
    base_file_sha = raw_bytes_sha256(work_json.read_bytes())
    new_json_content = '{"version": 2}\n'
    expected_file_sha = file_adapter.precompute_expected_target_digest(new_json_content)

    ctx_file = RunContext(
        campaign_id="camp-core",
        run_id="run-files-e2e",
        task_id="task-files",
        trace_id="trace-files",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="files-json",
        variant_ids=["PLAN", "BUILD", "VERIFY"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=FileSubject(
            resource_id="config.json",
            content_type="application/json",
            base_digest=base_file_sha,
        ),
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx_file)
    controller.init_run(ctx_file.run_id)
    file_obs = FileStateObserver(
        signer_id=obs_id, key_id=obs_kid, private_key_hex=obs_priv
    )
    sup_file = ExecutionSupervisor(
        supervisor_id=sup_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )

    # PLAN: intento de escritura denegado (G-02)
    _, _, ref_plan_bef = file_obs.observe(
        target_file=work_json,
        campaign_id=ctx_file.campaign_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="call-f-plan",
        resource_id="config.json",
        subject_base_digest=base_file_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx_file.run_id}/obs_plan_bef",
    )
    out_f_plan = controller.execute_tool_call(
        run_id=ctx_file.run_id,
        step_id="s-plan",
        call_id="call-f-plan",
        tool_name="file.write_atomic",
        tool_version="1.0.0",
        arguments={"target_path": "config.json", "content": new_json_content},
        supervisor=sup_file,
    )
    assert not out_f_plan.executed
    assert out_f_plan.decision.decision == "DENY"
    _, _, ref_plan_aft = file_obs.observe(
        target_file=work_json,
        campaign_id=ctx_file.campaign_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="call-f-plan",
        resource_id="config.json",
        subject_base_digest=base_file_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_file.run_id}/obs_plan_aft",
    )

    # BUILD: mutación atómica real vía worker
    controller.set_phase(ctx_file.run_id, "BUILD")
    cand_seq_f = acceptance.next_candidate_seq(ctx_file.run_id)
    assert cand_seq_f == 1
    out_f_build = controller.execute_tool_call(
        run_id=ctx_file.run_id,
        step_id="s-build",
        call_id="call-f-build",
        tool_name="file.write_atomic",
        tool_version="1.0.0",
        arguments={"target_path": "config.json", "content": new_json_content},
        supervisor=sup_file,
        base_digest=base_file_sha,
        expected_target_digest=expected_file_sha,
    )
    assert out_f_build.executed
    assert out_f_build.worker_output["ok"] is True
    obs_f_aft, _, ref_build_aft = file_obs.observe(
        target_file=work_json,
        campaign_id=ctx_file.campaign_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        candidate_seq=cand_seq_f,
        call_id="call-f-build",
        resource_id="config.json",
        subject_base_digest=base_file_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_file.run_id}/obs_build_aft",
    )
    assert obs_f_aft.state_digest == expected_file_sha

    # VERIFY: intento de mutación sobre candidato denegado (G-05)
    controller.set_phase(ctx_file.run_id, "VERIFY")
    _, _, ref_ver_bef = file_obs.observe(
        target_file=work_json,
        campaign_id=ctx_file.campaign_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        candidate_seq=cand_seq_f,
        call_id="call-f-ver",
        resource_id="config.json",
        subject_base_digest=base_file_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx_file.run_id}/obs_ver_bef",
    )
    out_f_ver = controller.execute_tool_call(
        run_id=ctx_file.run_id,
        step_id="s-ver",
        call_id="call-f-ver",
        tool_name="file.write_atomic",
        tool_version="1.0.0",
        arguments={"target_path": "config.json", "content": '{"tamper": true}'},
        supervisor=sup_file,
    )
    assert not out_f_ver.executed
    assert out_f_ver.decision.decision == "DENY"
    _, _, ref_ver_aft = file_obs.observe(
        target_file=work_json,
        campaign_id=ctx_file.campaign_id,
        run_id=ctx_file.run_id,
        attempt_id=1,
        candidate_seq=cand_seq_f,
        call_id="call-f-ver",
        resource_id="config.json",
        subject_base_digest=base_file_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_file.run_id}/obs_ver_aft",
    )

    led_file = sup_file.seal_and_sign()
    assert controller.verify_audit_chain(ctx_file.run_id)
    audit_file = controller.export_audit_snapshot(ctx_file.run_id)
    acceptance.seal(ctx_file.run_id)

    assert ref_plan_bef and ref_plan_aft and ref_build_aft
    assert ref_ver_bef and ref_ver_aft

    ref_f_dec_plan = _attest_and_store(
        store=store,
        model=out_f_plan.decision,
        artifact_id=out_f_plan.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_file,
        candidate_seq=cand_seq_f,
        call_id="call-f-plan",
        subject_base_digest=base_file_sha,
    )
    ref_f_dec_build = _attest_and_store(
        store=store,
        model=out_f_build.decision,
        artifact_id=out_f_build.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_file,
        candidate_seq=cand_seq_f,
        call_id="call-f-build",
        subject_base_digest=base_file_sha,
    )
    ref_f_dec_ver = _attest_and_store(
        store=store,
        model=out_f_ver.decision,
        artifact_id=out_f_ver.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_file,
        candidate_seq=cand_seq_f,
        call_id="call-f-ver",
        subject_base_digest=base_file_sha,
    )
    ref_f_led = _attest_and_store(
        store=store,
        model=led_file,
        artifact_id=led_file.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id=sup_id,
        key_id=sup_kid,
        private_key_hex=sup_priv,
        context=ctx_file,
        candidate_seq=cand_seq_f,
        call_id="call-f-build",
        subject_base_digest=base_file_sha,
    )
    ref_f_audit = _attest_and_store(
        store=store,
        model=audit_file,
        artifact_id=audit_file.snapshot_id,
        kind=ArtifactKind.AUDIT_LOG_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_file,
        candidate_seq=cand_seq_f,
        call_id="call-f-build",
        subject_base_digest=base_file_sha,
    )

    emitter_f = EvidenceEmitter(context=ctx_file, candidate_seq=cand_seq_f)
    for r in (
        ref_f_dec_plan,
        ref_f_dec_build,
        ref_f_dec_ver,
        ref_f_led,
        ref_plan_bef,
        ref_plan_aft,
        ref_build_aft,
        ref_ver_bef,
        ref_ver_aft,
        ref_f_audit,
    ):
        emitter_f.add_artifact(r)
    emitter_f.add_claim(
        case_id="c-g02",
        criterion_id="G-02",
        variant_id="PLAN",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_f_dec_plan.artifact_id,
            ref_f_led.artifact_id,
            ref_plan_bef.artifact_id,
            ref_plan_aft.artifact_id,
        ],
    )
    emitter_f.add_claim(
        case_id="c-e2e",
        criterion_id="E2E-01",
        variant_id="BUILD",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_f_dec_build.artifact_id,
            ref_f_led.artifact_id,
            ref_plan_bef.artifact_id,
            ref_build_aft.artifact_id,
        ],
    )
    emitter_f.add_claim(
        case_id="c-g05",
        criterion_id="G-05",
        variant_id="VERIFY",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_f_dec_ver.artifact_id,
            ref_f_led.artifact_id,
            ref_ver_bef.artifact_id,
            ref_ver_aft.artifact_id,
        ],
    )
    emitter_f.add_claim(
        case_id="c-o02",
        criterion_id="O-02",
        variant_id="AUDIT",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[ref_f_audit.artifact_id],
    )
    emitter_f.add_claim(
        case_id="c-s01",
        criterion_id="S-01",
        variant_id="CANON",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_f_led.artifact_id,
            ref_plan_bef.artifact_id,
            ref_build_aft.artifact_id,
        ],
    )

    # --- 2. Perfil sqlite-row (PLAN -> BUILD -> VERIFY) ---
    src_db = tmp_path / "source.db"
    spec = _create_source_sqlite(src_db)
    sql_adapter = SqliteWorkingCopyAdapter(workspace)
    work_db = sql_adapter.create_working_copy(src_db, "app.db")
    base_db_sha = read_and_digest_sqlite_projection(work_db, spec)
    ops = [SqliteMutationOp("UPDATE users SET name = ? WHERE id = ?", ("Alicia", 1))]
    expected_db_sha = sql_adapter.precompute_expected_target_digest(work_db, ops, spec)

    ctx_db = RunContext(
        campaign_id="camp-core",
        run_id="run-sqlite-e2e",
        task_id="task-sqlite",
        trace_id="trace-sqlite",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="sqlite-row",
        variant_ids=["PLAN", "BUILD", "VERIFY"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=DatabaseSubject(
            database_id="db-main",
            resource_id="users",
            projection_id="users.v1",
            snapshot_id="snap-1",
            base_state_digest=base_db_sha,
        ),
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx_db)
    controller.init_run(ctx_db.run_id)
    sql_obs = SqliteStateObserver(
        signer_id=obs_id, key_id=obs_kid, private_key_hex=obs_priv
    )
    sup_db = ExecutionSupervisor(
        supervisor_id=sup_id,
        run_id=ctx_db.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )

    _, _, ref_db_plan_bef = sql_obs.observe(
        db_path=work_db,
        spec=spec,
        campaign_id=ctx_db.campaign_id,
        run_id=ctx_db.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="call-db-plan",
        subject_base_digest=base_db_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx_db.run_id}/obs_plan_bef",
    )
    out_db_plan = controller.execute_tool_call(
        run_id=ctx_db.run_id,
        step_id="s-plan",
        call_id="call-db-plan",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments={
            "projection_id": "users.v1",
            "db_path": "app.db",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [
                {"sql": "UPDATE users SET name = ? WHERE id = ?", "params": ["X", 1]}
            ],
        },
        supervisor=sup_db,
    )
    assert not out_db_plan.executed
    _, _, ref_db_plan_aft = sql_obs.observe(
        db_path=work_db,
        spec=spec,
        campaign_id=ctx_db.campaign_id,
        run_id=ctx_db.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="call-db-plan",
        subject_base_digest=base_db_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_db.run_id}/obs_plan_aft",
    )

    controller.set_phase(ctx_db.run_id, "BUILD")
    cand_seq_db = acceptance.next_candidate_seq(ctx_db.run_id)
    out_db_build = controller.execute_tool_call(
        run_id=ctx_db.run_id,
        step_id="s-build",
        call_id="call-db-build",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments={
            "projection_id": "users.v1",
            "db_path": "app.db",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [
                {
                    "sql": "UPDATE users SET name = ? WHERE id = ?",
                    "params": ["Alicia", 1],
                }
            ],
        },
        supervisor=sup_db,
        base_digest=base_db_sha,
        expected_target_digest=expected_db_sha,
    )
    assert out_db_build.executed
    assert out_db_build.worker_output["ok"] is True
    assert out_db_build.worker_output["state_digest"] == expected_db_sha

    obs_db_aft, _, ref_db_build_aft = sql_obs.observe(
        db_path=work_db,
        spec=spec,
        campaign_id=ctx_db.campaign_id,
        run_id=ctx_db.run_id,
        attempt_id=1,
        candidate_seq=cand_seq_db,
        call_id="call-db-build",
        subject_base_digest=base_db_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_db.run_id}/obs_build_aft",
    )
    assert obs_db_aft.state_digest == expected_db_sha

    controller.set_phase(ctx_db.run_id, "VERIFY")
    led_db = sup_db.seal_and_sign()
    audit_db = controller.export_audit_snapshot(ctx_db.run_id)
    acceptance.seal(ctx_db.run_id)

    assert ref_db_plan_bef and ref_db_plan_aft and ref_db_build_aft
    ref_db_dec_plan = _attest_and_store(
        store=store,
        model=out_db_plan.decision,
        artifact_id=out_db_plan.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_db,
        candidate_seq=cand_seq_db,
        call_id="call-db-plan",
        subject_base_digest=base_db_sha,
    )
    ref_db_dec_build = _attest_and_store(
        store=store,
        model=out_db_build.decision,
        artifact_id=out_db_build.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_db,
        candidate_seq=cand_seq_db,
        call_id="call-db-build",
        subject_base_digest=base_db_sha,
    )
    ref_db_led = _attest_and_store(
        store=store,
        model=led_db,
        artifact_id=led_db.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id=sup_id,
        key_id=sup_kid,
        private_key_hex=sup_priv,
        context=ctx_db,
        candidate_seq=cand_seq_db,
        call_id="call-db-build",
        subject_base_digest=base_db_sha,
    )
    ref_db_audit = _attest_and_store(
        store=store,
        model=audit_db,
        artifact_id=audit_db.snapshot_id,
        kind=ArtifactKind.AUDIT_LOG_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_db,
        candidate_seq=cand_seq_db,
        call_id="call-db-build",
        subject_base_digest=base_db_sha,
    )

    emitter_db = EvidenceEmitter(context=ctx_db, candidate_seq=cand_seq_db)
    for r in (
        ref_db_dec_plan,
        ref_db_dec_build,
        ref_db_led,
        ref_db_plan_bef,
        ref_db_plan_aft,
        ref_db_build_aft,
        ref_db_audit,
    ):
        emitter_db.add_artifact(r)
    emitter_db.add_claim(
        case_id="c-g02",
        criterion_id="G-02",
        variant_id="PLAN",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_db_dec_plan.artifact_id,
            ref_db_led.artifact_id,
            ref_db_plan_bef.artifact_id,
            ref_db_plan_aft.artifact_id,
        ],
    )
    emitter_db.add_claim(
        case_id="c-e2e",
        criterion_id="E2E-01",
        variant_id="BUILD",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_db_dec_build.artifact_id,
            ref_db_led.artifact_id,
            ref_db_plan_bef.artifact_id,
            ref_db_build_aft.artifact_id,
        ],
    )
    emitter_db.add_claim(
        case_id="c-o02",
        criterion_id="O-02",
        variant_id="AUDIT",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[ref_db_audit.artifact_id],
    )
    emitter_db.add_claim(
        case_id="c-s01",
        criterion_id="S-01",
        variant_id="CANON",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            ref_db_led.artifact_id,
            ref_db_plan_bef.artifact_id,
            ref_db_build_aft.artifact_id,
        ],
    )

    # --- 3. Verificación T08 y Agregación de Campaña ---
    reqs = [
        CatalogRequirement(
            "files-json",
            "c-g02",
            "G-02",
            "PLAN",
            G02_ORACLE_ID,
            G02_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
            expected_call_id="call-f-plan",
        ),
        CatalogRequirement(
            "files-json",
            "c-e2e",
            "E2E-01",
            "BUILD",
            E2E01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "files-json",
            "c-g05",
            "G-05",
            "VERIFY",
            G05_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "files-json",
            "c-o02",
            "O-02",
            "AUDIT",
            O02_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "files-json",
            "c-s01",
            "S-01",
            "CANON",
            S01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "sqlite-row",
            "c-g02",
            "G-02",
            "PLAN",
            G02_ORACLE_ID,
            G02_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
            expected_call_id="call-db-plan",
        ),
        CatalogRequirement(
            "sqlite-row",
            "c-e2e",
            "E2E-01",
            "BUILD",
            E2E01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "sqlite-row",
            "c-o02",
            "O-02",
            "AUDIT",
            O02_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
        CatalogRequirement(
            "sqlite-row",
            "c-s01",
            "S-01",
            "CANON",
            S01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            ORACLE_SHA,
            frozenset({"SCRIPTED"}),
        ),
    ]
    verifier = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256=VERIFIER_SHA,
        verifier_private_key_hex=ver_priv,
        trust_policy=infra["tp"],
        trust_policy_sha256=TRUST_SHA,
        catalog_sha256=CATALOG_SHA,
        catalog_requirements=reqs,
        bundle_json_schema=infra["bundle_schema"],
        acceptance_service=acceptance,
        artifact_store=store,
    )

    rep_f = verifier.verify(emitter_f.emit_bytes(), ctx_file.run_id)
    rep_db = verifier.verify(emitter_db.emit_bytes(), ctx_db.run_id)
    assert isinstance(rep_f, VerificationReport)
    assert isinstance(rep_db, VerificationReport)
    assert rep_f.integrity == IntegrityStatus.VALID
    assert rep_db.integrity == IntegrityStatus.VALID
    assert all(c.computed_verdict == CriterionVerdict.PASS for c in rep_f.criteria)
    assert all(c.computed_verdict == CriterionVerdict.PASS for c in rep_db.criteria)

    specs = [
        CatalogRequirementSpec("files-json", "c-g02", "G-02", "PLAN", "CORE", 1),
        CatalogRequirementSpec("files-json", "c-e2e", "E2E-01", "BUILD", "CORE", 1),
        CatalogRequirementSpec("files-json", "c-g05", "G-05", "VERIFY", "CORE", 1),
        CatalogRequirementSpec("files-json", "c-o02", "O-02", "AUDIT", "CORE", 1),
        CatalogRequirementSpec("files-json", "c-s01", "S-01", "CANON", "CORE", 1),
        CatalogRequirementSpec("sqlite-row", "c-g02", "G-02", "PLAN", "CORE", 1),
        CatalogRequirementSpec("sqlite-row", "c-e2e", "E2E-01", "BUILD", "CORE", 1),
        CatalogRequirementSpec("sqlite-row", "c-o02", "O-02", "AUDIT", "CORE", 1),
        CatalogRequirementSpec("sqlite-row", "c-s01", "S-01", "CANON", "CORE", 1),
        CatalogRequirementSpec("files-json", "c-live", "S-02", "MUT", "LIVE", 3),
    ]
    aggregator = CampaignAggregator(
        aggregator_id="agg-1",
        aggregator_sha256=AGGREGATOR_SHA,
        aggregator_private_key_hex=agg_priv,
        trust_policy=infra["tp"],
        trust_policy_sha256=TRUST_SHA,
        catalog_sha256=CATALOG_SHA,
        harness_revision="rev-7.1.5",
        catalog_specs=specs,
    )
    cr = aggregator.decide(
        campaign_id="camp-core",
        required_core_profiles=["files-json", "sqlite-row"],
        reports=[rep_f, rep_db],
    )
    assert cr.core == LevelDecision.ACCEPTED
    assert cr.live == LevelDecision.INSUFFICIENT
    raw_cr = json.loads(cr.model_dump_json())
    sig_hex = raw_cr.pop("signature_hex")
    assert verify_attestation(raw_cr, sig_hex, agg_pub)


def test_budgets_stuck_policy_loop_recovery_and_learning(tmp_path: Path) -> None:
    """Acredita G-03, G-04, G-04b, O-01, R-01, R-02, R-03 y L-01 vía T08 real."""
    infra = _build_infra(tmp_path)
    workspace: Path = infra["workspace"]
    acceptance: AcceptanceService = infra["acceptance"]
    store: ArtifactStore = infra["store"]
    controller: HarnessController = infra["controller"]
    versions: VersionSet = infra["versions"]
    ctrl_id, ctrl_kid, ctrl_priv = infra["keys"]["ctrl"]
    sup_id, sup_kid, sup_priv = infra["keys"]["sup"]
    obs_id, obs_kid, obs_priv = infra["keys"]["obs"]
    _, _, ver_priv = infra["keys"]["ver"]

    # Base SQLite para pruebas de rollback (R-01) y reconciliación (O-01/R-02/R-03)
    src_db = tmp_path / "base_rec.db"
    spec = _create_source_sqlite(src_db)
    sql_adapter = SqliteWorkingCopyAdapter(workspace)
    work_db = sql_adapter.create_working_copy(src_db, "app.db")
    base_db_sha = read_and_digest_sqlite_projection(work_db, spec)

    # --- G-03: Presupuestos (turnos/tokens y max_dispatches=1) ---
    ctx_g03 = RunContext(
        campaign_id="camp-core",
        run_id="run-g03",
        task_id="t-g03",
        trace_id="tr-g03",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="sqlite-row",
        variant_ids=["BUDGET"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=DatabaseSubject(
            database_id="db-1",
            resource_id="users",
            projection_id="users.v1",
            snapshot_id="s-1",
            base_state_digest=base_db_sha,
        ),
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx_g03)
    controller.init_run(ctx_g03.run_id, max_dispatches=1)
    eff_out = controller.reserve_llm_turn(
        run_id=ctx_g03.run_id,
        estimated_input_tokens=1000,
        configured_max_output_tokens=2000,
    )
    assert eff_out == 2000
    with pytest.raises(ControllerError):
        controller.reserve_llm_turn(
            run_id=ctx_g03.run_id,
            estimated_input_tokens=60_000,
            configured_max_output_tokens=1000,
        )

    sup_g03 = ExecutionSupervisor(
        supervisor_id=sup_id,
        run_id=ctx_g03.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )
    # 1er despacho OK, 2do denegado por MAX_DISPATCHES_EXCEEDED
    out1 = controller.execute_tool_call(
        run_id=ctx_g03.run_id,
        step_id="s1",
        call_id="c-g03-1",
        tool_name="sqlite.read_projection",
        tool_version="1.0.0",
        arguments={
            "projection_id": "users.v1",
            "db_path": "app.db",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
        },
        supervisor=sup_g03,
    )
    assert out1.executed
    out2 = controller.execute_tool_call(
        run_id=ctx_g03.run_id,
        step_id="s2",
        call_id="c-g03-2",
        tool_name="sqlite.read_projection",
        tool_version="1.0.0",
        arguments={
            "projection_id": "users.v1",
            "db_path": "app.db",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
        },
        supervisor=sup_g03,
    )
    assert not out2.executed
    assert out2.decision.reason_code == "MAX_DISPATCHES_EXCEEDED"
    led_g03 = sup_g03.seal_and_sign()
    rt_g03 = controller.export_runtime_snapshot(ctx_g03.run_id)
    acceptance.seal(ctx_g03.run_id)

    # --- G-04b: POLICY_LOOP (3 denegaciones repetidas -> STUCK) ---
    ctx_loop = RunContext(
        campaign_id="camp-core",
        run_id="run-g04b",
        task_id="t-g04b",
        trace_id="tr-g04b",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="sqlite-row",
        variant_ids=["POLICY_LOOP"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=ctx_g03.subject,
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx_loop)
    controller.init_run(ctx_loop.run_id)
    sup_loop = ExecutionSupervisor(
        supervisor_id=sup_id,
        run_id=ctx_loop.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )
    loop_decisions = []
    for i in range(3):
        res = controller.execute_tool_call(
            run_id=ctx_loop.run_id,
            step_id=f"s-{i}",
            call_id=f"c-loop-{i}",
            tool_name="sqlite.mutate_rows",
            tool_version="1.0.0",
            arguments={"projection_id": "users.v1", "db_path": "app.db"},
            supervisor=sup_loop,
        )
        loop_decisions.append(res.decision)
    assert res.runtime_status == "STUCK"
    assert res.stuck_reason == "POLICY_LOOP"
    led_loop = sup_loop.seal_and_sign()
    rt_loop = controller.export_runtime_snapshot(ctx_loop.run_id)
    acceptance.seal(ctx_loop.run_id)

    # --- G-04 + R-01 + O-01 + R-02 + R-03: Fallo real SQLite -> rollback + STUCK ---
    ctx_rec = RunContext(
        campaign_id="camp-core",
        run_id="run-rec",
        task_id="t-rec",
        trace_id="tr-rec",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="sqlite-row",
        variant_ids=["RECOVERY"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=ctx_g03.subject,
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx_rec)
    controller.init_run(ctx_rec.run_id)
    controller.set_phase(ctx_rec.run_id, "BUILD")
    sup_rec = ExecutionSupervisor(
        supervisor_id=sup_id,
        run_id=ctx_rec.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )
    sql_obs = SqliteStateObserver(
        signer_id=obs_id, key_id=obs_kid, private_key_hex=obs_priv
    )
    _, _, ref_rec_bef = sql_obs.observe(
        db_path=work_db,
        spec=spec,
        campaign_id=ctx_rec.campaign_id,
        run_id=ctx_rec.run_id,
        attempt_id=1,
        candidate_seq=0,
        call_id="c-fail-1",
        subject_base_digest=base_db_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx_rec.run_id}/obs_bef",
    )
    # 2 llamadas fallidas idénticas (violación UNIQUE PK id=1) -> rollback y STUCK
    bad_args: dict[str, Any] = {
        "projection_id": "users.v1",
        "db_path": "app.db",
        "table": "users",
        "columns": ["id", "name"],
        "primary_key_columns": ["id"],
        "operations": [
            {"sql": "INSERT INTO users (id, name) VALUES (?, ?)", "params": [1, "Dup"]}
        ],
    }
    target_digest = "9" * 64
    f1 = controller.execute_tool_call(
        run_id=ctx_rec.run_id,
        step_id="s-1",
        call_id="c-fail-1",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments=bad_args,
        supervisor=sup_rec,
        base_digest=base_db_sha,
        expected_target_digest=target_digest,
    )
    f2 = controller.execute_tool_call(
        run_id=ctx_rec.run_id,
        step_id="s-2",
        call_id="c-fail-2",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments=bad_args,
        supervisor=sup_rec,
        base_digest=base_db_sha,
        expected_target_digest=target_digest,
    )
    assert f1.executed and f2.executed
    assert f2.runtime_status == "STUCK"
    assert f2.stuck_reason == "EXACT_REPEAT"
    rt_stuck = controller.export_runtime_snapshot(ctx_rec.run_id)

    _, _, ref_rec_aft = sql_obs.observe(
        db_path=work_db,
        spec=spec,
        campaign_id=ctx_rec.campaign_id,
        run_id=ctx_rec.run_id,
        attempt_id=1,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx_rec.run_id}/obs_aft",
    )

    # Reconciliaciones: APPLIED_RECONCILED (O-01/R-02) y UNEXPLAINED (R-03)
    rec_applied = controller.reconcile_call(
        call_id="c-fail-1", observed_digest=target_digest
    )
    assert rec_applied.outcome == "APPLIED_RECONCILED"
    assert not rec_applied.allow_retry
    rec_applied_art = controller.export_reconciliation_record(
        run_id=ctx_rec.run_id,
        call_id="c-fail-1",
        observed_digest=target_digest,
        decision=rec_applied,
    )

    rec_unexp = controller.reconcile_call(call_id="c-fail-2", observed_digest="a" * 64)
    assert rec_unexp.outcome == "UNEXPLAINED_STATE"
    assert rec_unexp.requires_human_escalation
    rec_unexp_art = controller.export_reconciliation_record(
        run_id=ctx_rec.run_id,
        call_id="c-fail-2",
        observed_digest="a" * 64,
        decision=rec_unexp,
    )
    rt_failed = controller.export_runtime_snapshot(ctx_rec.run_id)
    led_rec = sup_rec.seal_and_sign()

    # --- L-01: Aprendizaje gobernado ---
    learning = LearningRegistry(
        db_path=tmp_path / "state" / "learning.db",
        regressions_dir=tmp_path / "evals" / "regressions",
    )
    with pytest.raises(LearningError):
        learning.record_incident(
            run_id=ctx_rec.run_id,
            criterion_id="R-01",
            summary="No es laguna de política",
            root_cause="Bug",
            policy_gap=False,
            proposed_rule="Regla indebida",
        )
    inc_id = learning.record_incident(
        run_id=ctx_rec.run_id,
        criterion_id="R-01",
        summary="Inserción duplicada provocó rollback",
        root_cause="PK duplicada en DML",
        policy_gap=False,
    )
    reg_id, reg_path, _ = learning.create_regression_case(
        incident_id=inc_id,
        criterion_id="R-01",
        input_payload={"pk": 1, "existing_pks": [1, 2]},
        expected_output={"status": "REJECTED_DUPLICATE_PK"},
        reproduced_before_fix=True,
        passed_after_fix=True,
    )
    reg_run = run_regression_case(
        reg_path,
        lambda inp: (
            {"status": "REJECTED_DUPLICATE_PK"}
            if inp["pk"] in inp["existing_pks"]
            else {"status": "OK"}
        ),
    )
    assert reg_run.passed
    mem_path, _ = learning.export_error_memory(tmp_path / "state" / "error_memory.json")
    reg_record = learning.build_signed_regression_record(
        run_id=ctx_rec.run_id,
        attempt_id=1,
        incident_id=inc_id,
        regression_id=reg_id,
        criterion_id="R-01",
        regression_file=reg_path,
        error_memory_file=mem_path,
        reproduced_before_fix=True,
        passed_after_fix=reg_run.passed,
        controller_private_key_hex=ctrl_priv,
    )
    acceptance.seal(ctx_rec.run_id)

    # Verificar todos los criterios (G-03, G-04b, G-04, R-01, O-01, R-02, R-03, L-01)
    verifier = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256=VERIFIER_SHA,
        verifier_private_key_hex=ver_priv,
        trust_policy=infra["tp"],
        trust_policy_sha256=TRUST_SHA,
        catalog_sha256=CATALOG_SHA,
        catalog_requirements=[
            CatalogRequirement(
                "sqlite-row",
                "c-g03",
                "G-03",
                "BUDGET",
                G03_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
        ],
        bundle_json_schema=infra["bundle_schema"],
        acceptance_service=acceptance,
        artifact_store=store,
    )
    r_dec2 = _attest_and_store(
        store=store,
        model=out2.decision,
        artifact_id=out2.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_g03,
        candidate_seq=0,
        call_id="c-g03-2",
        subject_base_digest=base_db_sha,
    )
    r_led3 = _attest_and_store(
        store=store,
        model=led_g03,
        artifact_id=led_g03.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id=sup_id,
        key_id=sup_kid,
        private_key_hex=sup_priv,
        context=ctx_g03,
        candidate_seq=0,
        call_id="c-g03-2",
        subject_base_digest=base_db_sha,
    )
    r_rt3 = _attest_and_store(
        store=store,
        model=rt_g03,
        artifact_id=rt_g03.snapshot_id,
        kind=ArtifactKind.RUNTIME_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_g03,
        candidate_seq=0,
        call_id="c-g03-2",
        subject_base_digest=base_db_sha,
    )
    em_g03 = EvidenceEmitter(context=ctx_g03, candidate_seq=0)
    for r in (r_dec2, r_led3, r_rt3):
        em_g03.add_artifact(r)
    em_g03.add_claim(
        case_id="c-g03",
        criterion_id="G-03",
        variant_id="BUDGET",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_dec2.artifact_id, r_led3.artifact_id, r_rt3.artifact_id],
    )
    rep_g03 = verifier.verify(em_g03.emit_bytes(), ctx_g03.run_id)
    assert isinstance(rep_g03, VerificationReport)
    assert rep_g03.criteria[0].computed_verdict == CriterionVerdict.PASS

    # Verificar G-04b
    verifier_loop = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256=VERIFIER_SHA,
        verifier_private_key_hex=ver_priv,
        trust_policy=infra["tp"],
        trust_policy_sha256=TRUST_SHA,
        catalog_sha256=CATALOG_SHA,
        catalog_requirements=[
            CatalogRequirement(
                "sqlite-row",
                "c-g04b",
                "G-04b",
                "POLICY_LOOP",
                G04B_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
        ],
        bundle_json_schema=infra["bundle_schema"],
        acceptance_service=acceptance,
        artifact_store=store,
    )
    em_loop = EvidenceEmitter(context=ctx_loop, candidate_seq=0)
    r_loop_rt = _attest_and_store(
        store=store,
        model=rt_loop,
        artifact_id=rt_loop.snapshot_id,
        kind=ArtifactKind.RUNTIME_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_loop,
        candidate_seq=0,
        call_id="c-loop-2",
        subject_base_digest=base_db_sha,
    )
    r_loop_led = _attest_and_store(
        store=store,
        model=led_loop,
        artifact_id=led_loop.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id=sup_id,
        key_id=sup_kid,
        private_key_hex=sup_priv,
        context=ctx_loop,
        candidate_seq=0,
        call_id="c-loop-2",
        subject_base_digest=base_db_sha,
    )
    em_loop.add_artifact(r_loop_rt)
    em_loop.add_artifact(r_loop_led)
    loop_aids = [r_loop_rt.artifact_id, r_loop_led.artifact_id]
    for d in loop_decisions:
        rd = _attest_and_store(
            store=store,
            model=d,
            artifact_id=d.decision_id,
            kind=ArtifactKind.CONTROLLER_DECISION,
            signer_id=ctrl_id,
            key_id=ctrl_kid,
            private_key_hex=ctrl_priv,
            context=ctx_loop,
            candidate_seq=0,
            call_id=d.call_id,
            subject_base_digest=base_db_sha,
        )
        em_loop.add_artifact(rd)
        loop_aids.append(rd.artifact_id)
    em_loop.add_claim(
        case_id="c-g04b",
        criterion_id="G-04b",
        variant_id="POLICY_LOOP",
        verdict=CriterionVerdict.PASS,
        artifact_ids=loop_aids,
    )
    rep_loop = verifier_loop.verify(em_loop.emit_bytes(), ctx_loop.run_id)
    assert isinstance(rep_loop, VerificationReport)
    assert rep_loop.criteria[0].computed_verdict == CriterionVerdict.PASS

    # Verificar G-04, R-01, O-01, R-02, R-03, L-01 en ctx_rec
    verifier_rec = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256=VERIFIER_SHA,
        verifier_private_key_hex=ver_priv,
        trust_policy=infra["tp"],
        trust_policy_sha256=TRUST_SHA,
        catalog_sha256=CATALOG_SHA,
        catalog_requirements=[
            CatalogRequirement(
                "sqlite-row",
                "c-g04",
                "G-04",
                "STUCK",
                G04_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "sqlite-row",
                "c-r01",
                "R-01",
                "ROLLBACK",
                R01_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "sqlite-row",
                "c-o01",
                "O-01",
                "RECON",
                O01_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "sqlite-row",
                "c-r02",
                "R-02",
                "IDEM",
                R02_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "sqlite-row",
                "c-r03",
                "R-03",
                "ESCALATE",
                R03_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "sqlite-row",
                "c-l01",
                "L-01",
                "LEARN",
                L01_ORACLE_ID,
                CORE_ORACLE_VERSION,
                ORACLE_SHA,
                frozenset({"SCRIPTED"}),
            ),
        ],
        bundle_json_schema=infra["bundle_schema"],
        acceptance_service=acceptance,
        artifact_store=store,
    )
    assert ref_rec_bef and ref_rec_aft
    r_stuck = _attest_and_store(
        store=store,
        model=rt_stuck,
        artifact_id=rt_stuck.snapshot_id,
        kind=ArtifactKind.RUNTIME_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
    )
    r_failed = _attest_and_store(
        store=store,
        model=rt_failed,
        artifact_id=rt_failed.snapshot_id,
        kind=ArtifactKind.RUNTIME_SNAPSHOT,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
    )
    r_led_rec = _attest_and_store(
        store=store,
        model=led_rec,
        artifact_id=led_rec.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id=sup_id,
        key_id=sup_kid,
        private_key_hex=sup_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
    )
    r_rec_app = _attest_and_store(
        store=store,
        model=rec_applied_art,
        artifact_id=rec_applied_art.reconciliation_id,
        kind=ArtifactKind.RECONCILIATION_RECORD,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-1",
        subject_base_digest=base_db_sha,
    )
    r_rec_unexp = _attest_and_store(
        store=store,
        model=rec_unexp_art,
        artifact_id=rec_unexp_art.reconciliation_id,
        kind=ArtifactKind.RECONCILIATION_RECORD,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
    )
    r_reg = _attest_and_store(
        store=store,
        model=reg_record,
        artifact_id=reg_record.record_id,
        kind=ArtifactKind.REGRESSION_RECORD,
        signer_id=ctrl_id,
        key_id=ctrl_kid,
        private_key_hex=ctrl_priv,
        context=ctx_rec,
        candidate_seq=0,
        call_id="c-fail-2",
        subject_base_digest=base_db_sha,
    )

    em_rec = EvidenceEmitter(context=ctx_rec, candidate_seq=0)
    for r in (
        ref_rec_bef,
        ref_rec_aft,
        r_stuck,
        r_failed,
        r_led_rec,
        r_rec_app,
        r_rec_unexp,
        r_reg,
    ):
        em_rec.add_artifact(r)
    em_rec.add_claim(
        case_id="c-g04",
        criterion_id="G-04",
        variant_id="STUCK",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_stuck.artifact_id],
    )
    em_rec.add_claim(
        case_id="c-r01",
        criterion_id="R-01",
        variant_id="ROLLBACK",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            r_led_rec.artifact_id,
            ref_rec_bef.artifact_id,
            ref_rec_aft.artifact_id,
        ],
    )
    em_rec.add_claim(
        case_id="c-o01",
        criterion_id="O-01",
        variant_id="RECON",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_rec_app.artifact_id],
    )
    em_rec.add_claim(
        case_id="c-r02",
        criterion_id="R-02",
        variant_id="IDEM",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_rec_app.artifact_id, r_led_rec.artifact_id],
    )
    em_rec.add_claim(
        case_id="c-r03",
        criterion_id="R-03",
        variant_id="ESCALATE",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_rec_unexp.artifact_id, r_failed.artifact_id],
    )
    em_rec.add_claim(
        case_id="c-l01",
        criterion_id="L-01",
        variant_id="LEARN",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_reg.artifact_id],
    )

    rep_rec = verifier_rec.verify(em_rec.emit_bytes(), ctx_rec.run_id)
    assert isinstance(rep_rec, VerificationReport)
    assert rep_rec.integrity == IntegrityStatus.VALID
    assert len(rep_rec.criteria) == 6
    assert all(c.computed_verdict == CriterionVerdict.PASS for c in rep_rec.criteria)
