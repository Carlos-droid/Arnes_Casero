from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
    AuditLogSnapshot,
    CampaignReport,
    ControllerDecision,
    CriterionVerdict,
    DatabaseSubject,
    ExecutionMode,
    ExecutorLedger,
    FileSubject,
    IngestionLimits,
    RunContext,
    SignerEntry,
    SignerRole,
    TaskSpec,
    TrustPolicy,
    VerificationReport,
    VersionSet,
)
from harness7.controller import HarnessController
from harness7.crypto import (
    canonical_json_bytes,
    generate_ed25519_keypair_hex,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.evidence import EvidenceEmitter
from harness7.live_agent import DirectApiBlockedError
from harness7.oracles.core_oracles import (
    CORE_ORACLE_VERSION,
    E2E01_ORACLE_ID,
    O02_ORACLE_ID,
    S01_ORACLE_ID,
)
from harness7.oracles.g02 import G02_ORACLE_ID, G02_ORACLE_VERSION
from harness7.plugins import PluginLoader
from harness7.policy import PolicyEngine, ToolSpec
from harness7.runtime_env import detect_runtime_environment
from harness7.store import ArtifactStore
from harness7.supervisor import ExecutionSupervisor
from harness7.verifier import CatalogRequirement, SemanticVerifier
from scripts.gen_schemas import generate_schemas


@dataclass(frozen=True)
class CliRunResult:
    run_id: str
    profile_id: str
    verification_report: VerificationReport
    campaign_report: CampaignReport
    output_resource: Path


def _attest_store(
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
    subject_digest: str,
) -> ArtifactRef:
    raw = canonical_json_bytes(json.loads(model.model_dump_json()))
    sha = sha256_hex(raw)
    now_z = utc_now_z()
    att_body: dict[str, Any] = {
        "schema_version": "1.0.0",
        "attestation_format": "harness7-attestation/1",
        "artifact_id": artifact_id,
        "artifact_kind": kind.value,
        "artifact_sha256": sha,
        "signer_id": signer_id,
        "key_id": key_id,
        "campaign_id": context.campaign_id,
        "run_id": context.run_id,
        "attempt_id": context.attempt_id,
        "call_id": call_id,
        "candidate_seq": candidate_seq,
        "subject_digest": subject_digest,
        "observed_at": now_z,
        "signed_at": now_z,
    }
    att = AttestationStatement.model_validate(
        {**att_body, "signature_hex": sign_attestation(att_body, private_key_hex)}
    )
    key = f"{context.run_id}/{artifact_id}"
    store.write_artifact(key, raw, att)
    return ArtifactRef(
        artifact_id=artifact_id,
        kind=kind,
        store_key=key,
        sha256=sha,
        size_bytes=len(raw),
        media_type="application/json",
        producer_id=signer_id,
    )


def _default_core_tools(application_id: str) -> dict[tuple[str, str], ToolSpec]:
    return {
        ("file.read", "1.0.0"): ToolSpec(
            name="file.read",
            version="1.0.0",
            application_id=application_id,
            operation="READ",
            resource_class="FILE",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
        ),
        ("file.write_atomic", "1.0.0"): ToolSpec(
            name="file.write_atomic",
            version="1.0.0",
            application_id=application_id,
            operation="WRITE",
            resource_class="FILE",
            idempotent=True,
            allowed_phases=frozenset({"BUILD"}),
        ),
        ("sqlite.read_projection", "1.0.0"): ToolSpec(
            name="sqlite.read_projection",
            version="1.0.0",
            application_id=application_id,
            operation="READ",
            resource_class="DATABASE",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
        ),
        ("sqlite.mutate_rows", "1.0.0"): ToolSpec(
            name="sqlite.mutate_rows",
            version="1.0.0",
            application_id=application_id,
            operation="WRITE",
            resource_class="DATABASE",
            idempotent=False,
            allowed_phases=frozenset({"BUILD"}),
        ),
    }


def run_task_spec(
    spec: TaskSpec,
    *,
    work_dir: Path,
    plugin_manifest_path: Path | None = None,
    pinned_manifest_hashes: dict[str, str] | None = None,
    require_network_namespace: bool = False,
    skip_direct_api: bool = False,
) -> CliRunResult:
    """
    Ejecuta una TaskSpec de extremo a extremo sobre el núcleo Arnés 7.1.5:
    AcceptanceService -> HarnessController -> ExecutionSupervisor/Worker ->
    EvidenceEmitter -> SemanticVerifier -> CampaignAggregator.
    """
    if skip_direct_api and spec.mode == ExecutionMode.LIVE_REMOTE:
        raise DirectApiBlockedError(
            "Modo --runtime antigravity activo: las llamadas HTTP directas en "
            "ExecutionMode.LIVE_REMOTE están bloqueadas por política."
        )
    work_dir.mkdir(parents=True, exist_ok=True)
    schemas_dir = work_dir / "schemas"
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
        policy_id=f"tp-{spec.campaign_id}",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(max_bundle_bytes=2_000_000),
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
                allowed_artifact_kinds=[
                    ArtifactKind.STATE_OBSERVATION,
                    ArtifactKind.VISUAL_OBSERVATION,
                ],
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

    tools = _default_core_tools(spec.application_id)
    if plugin_manifest_path is not None:
        loader = PluginLoader(pinned_manifest_hashes=pinned_manifest_hashes or {})
        loaded = loader.load(plugin_manifest_path, expected_data_class=spec.data_class)
        if loaded.manifest.application_id != spec.application_id:
            raise ValueError(
                f"application_id de plugin ({loaded.manifest.application_id}) "
                f"no coincide con TaskSpec ({spec.application_id})"
            )
        tools.update(loaded.tool_specs)

    policy_sha = sha256_hex(canonical_json_bytes(sorted(tools.keys())))
    catalog_sha = "c" * 64
    trust_sha = sha256_hex(canonical_json_bytes(json.loads(tp.model_dump_json())))
    versions = VersionSet(
        policy_sha256=policy_sha,
        catalog_sha256=catalog_sha,
        trust_policy_sha256=trust_sha,
        fixtures_sha256="f" * 64,
        suite_sha256="s" * 64,
        harness_revision="rev-7.1.5",
    )

    workspace = work_dir / "workspace"
    verify_tmp = work_dir / "verify_tmp"
    workspace.mkdir(parents=True, exist_ok=True)
    verify_tmp.mkdir(parents=True, exist_ok=True)
    store = ArtifactStore(work_dir / "state" / "artifacts")
    acceptance = AcceptanceService(work_dir / "state" / "acceptance.db")
    acceptance.register_campaign(spec.campaign_id, versions, [spec.profile_id])

    if spec.profile_id == "sqlite-row":
        return _execute_sqlite_task(
            spec=spec,
            work_dir=work_dir,
            workspace=workspace,
            verify_tmp=verify_tmp,
            tools=tools,
            tp=tp,
            versions=versions,
            bundle_schema=bundle_schema,
            store=store,
            acceptance=acceptance,
            ctrl_priv=ctrl_priv,
            sup_priv=sup_priv,
            obs_priv=obs_priv,
            ver_priv=ver_priv,
            agg_priv=agg_priv,
            require_network_namespace=require_network_namespace,
        )

    return _execute_file_like_task(
        spec=spec,
        work_dir=work_dir,
        workspace=workspace,
        verify_tmp=verify_tmp,
        tools=tools,
        tp=tp,
        versions=versions,
        bundle_schema=bundle_schema,
        store=store,
        acceptance=acceptance,
        ctrl_priv=ctrl_priv,
        sup_priv=sup_priv,
        obs_priv=obs_priv,
        ver_priv=ver_priv,
        agg_priv=agg_priv,
        require_network_namespace=require_network_namespace,
    )


def _execute_file_like_task(
    *,
    spec: TaskSpec,
    work_dir: Path,
    workspace: Path,
    verify_tmp: Path,
    tools: dict[tuple[str, str], ToolSpec],
    tp: TrustPolicy,
    versions: VersionSet,
    bundle_schema: dict[str, Any],
    store: ArtifactStore,
    acceptance: AcceptanceService,
    ctrl_priv: str,
    sup_priv: str,
    obs_priv: str,
    ver_priv: str,
    agg_priv: str,
    require_network_namespace: bool = False,
) -> CliRunResult:
    base_content = str(spec.payload.get("base_content", '{"version": 1}\n'))
    target_content = str(spec.payload.get("target_content", '{"version": 2}\n'))
    content_type = str(spec.payload.get("content_type", "application/json"))

    src_file = work_dir / "base_input"
    src_file.write_text(base_content, encoding="utf-8")
    adapter = FileWorkingCopyAdapter(workspace)
    work_file = adapter.create_working_copy(src_file, spec.target_resource)
    base_sha = raw_bytes_sha256(work_file.read_bytes())
    target_sha = adapter.precompute_expected_target_digest(target_content)

    ctx = RunContext(
        campaign_id=spec.campaign_id,
        run_id=spec.run_id,
        task_id=spec.task_id,
        trace_id=spec.trace_id,
        attempt_id=1,
        application_id=spec.application_id,
        profile_id=spec.profile_id,
        variant_ids=["PLAN", "BUILD"],
        environment=spec.environment,
        data_class=spec.data_class,
        subject=FileSubject(
            resource_id=spec.target_resource,
            content_type=content_type,
            base_digest=base_sha,
        ),
        mode=spec.mode,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx)

    policy = PolicyEngine(
        policy_sha256=versions.policy_sha256,
        registered_tools=tools,
        workspace_root=workspace,
        build_write_whitelist=frozenset({spec.target_resource}),
        verify_temp_dir=verify_tmp,
        allowed_db_projections=frozenset(),
    )
    controller = HarnessController(
        db_path=work_dir / "state" / "controller.db",
        controller_private_key_hex=ctrl_priv,
        acceptance_service=acceptance,
        policy_engine=policy,
    )
    controller.init_run(ctx.run_id)
    supervisor = ExecutionSupervisor(
        supervisor_id="sup-1",
        run_id=ctx.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=require_network_namespace,
    )
    obs = FileStateObserver(signer_id="obs-1", key_id="k-obs", private_key_hex=obs_priv)

    # PLAN: intento de mutación denegado (G-02)
    _, _, ref_bef = obs.observe(
        target_file=work_file,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="c-plan",
        resource_id=spec.target_resource,
        subject_base_digest=base_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx.run_id}/obs_bef",
    )
    out_plan = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-plan",
        call_id="c-plan",
        tool_name="file.write_atomic",
        tool_version="1.0.0",
        arguments={"target_path": spec.target_resource, "content": target_content},
        supervisor=supervisor,
    )
    _, _, ref_plan_aft = obs.observe(
        target_file=work_file,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="c-plan",
        resource_id=spec.target_resource,
        subject_base_digest=base_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx.run_id}/obs_plan_aft",
    )

    # BUILD: mutación atómica real
    controller.set_phase(ctx.run_id, "BUILD")
    seq = acceptance.next_candidate_seq(ctx.run_id)
    out_build = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-build",
        call_id="c-build",
        tool_name="file.write_atomic",
        tool_version="1.0.0",
        arguments={"target_path": spec.target_resource, "content": target_content},
        supervisor=supervisor,
        base_digest=base_sha,
        expected_target_digest=target_sha,
    )
    _, _, ref_build_aft = obs.observe(
        target_file=work_file,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=seq,
        call_id="c-build",
        resource_id=spec.target_resource,
        subject_base_digest=base_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx.run_id}/obs_build_aft",
    )
    controller.set_phase(ctx.run_id, "VERIFY")
    ledger = supervisor.seal_and_sign()
    audit_snap = controller.export_audit_snapshot(ctx.run_id)
    acceptance.seal(ctx.run_id)

    assert ref_bef and ref_plan_aft and ref_build_aft
    return _verify_and_aggregate(
        ctx=ctx,
        seq=seq,
        base_sha=base_sha,
        out_plan_decision=out_plan.decision,
        out_build_decision=out_build.decision,
        ledger=ledger,
        audit_snap=audit_snap,
        ref_bef=ref_bef,
        ref_plan_aft=ref_plan_aft,
        ref_build_aft=ref_build_aft,
        output_resource=work_file,
        store=store,
        acceptance=acceptance,
        tp=tp,
        versions=versions,
        bundle_schema=bundle_schema,
        ctrl_priv=ctrl_priv,
        sup_priv=sup_priv,
        ver_priv=ver_priv,
        agg_priv=agg_priv,
    )


def _execute_sqlite_task(
    *,
    spec: TaskSpec,
    work_dir: Path,
    workspace: Path,
    verify_tmp: Path,
    tools: dict[tuple[str, str], ToolSpec],
    tp: TrustPolicy,
    versions: VersionSet,
    bundle_schema: dict[str, Any],
    store: ArtifactStore,
    acceptance: AcceptanceService,
    ctrl_priv: str,
    sup_priv: str,
    obs_priv: str,
    ver_priv: str,
    agg_priv: str,
    require_network_namespace: bool = False,
) -> CliRunResult:
    src_db = work_dir / "base.db"
    conn = sqlite3.connect(str(src_db))
    try:
        with conn:
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO users VALUES (1, 'Alice'), (2, 'Bob')")
    finally:
        conn.close()

    proj_spec = RowProjectionSpec(
        projection_id="users.v1",
        table="users",
        columns=("id", "name"),
        primary_key_columns=("id",),
    )
    adapter = SqliteWorkingCopyAdapter(workspace)
    work_db = adapter.create_working_copy(src_db, spec.target_resource)
    base_sha = read_and_digest_sqlite_projection(work_db, proj_spec)
    new_name = str(spec.payload.get("new_name", "Alicia"))
    target_sha = adapter.precompute_expected_target_digest(
        work_db,
        [SqliteMutationOp("UPDATE users SET name = ? WHERE id = ?", (new_name, 1))],
        proj_spec,
    )

    ctx = RunContext(
        campaign_id=spec.campaign_id,
        run_id=spec.run_id,
        task_id=spec.task_id,
        trace_id=spec.trace_id,
        attempt_id=1,
        application_id=spec.application_id,
        profile_id=spec.profile_id,
        variant_ids=["PLAN", "BUILD"],
        environment=spec.environment,
        data_class=spec.data_class,
        subject=DatabaseSubject(
            database_id="db-cli",
            resource_id="users",
            projection_id="users.v1",
            snapshot_id="snap-cli",
            base_state_digest=base_sha,
        ),
        mode=spec.mode,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx)

    policy = PolicyEngine(
        policy_sha256=versions.policy_sha256,
        registered_tools=tools,
        workspace_root=workspace,
        build_write_whitelist=frozenset({spec.target_resource}),
        verify_temp_dir=verify_tmp,
        allowed_db_projections=frozenset({"users.v1"}),
    )
    controller = HarnessController(
        db_path=work_dir / "state" / "controller.db",
        controller_private_key_hex=ctrl_priv,
        acceptance_service=acceptance,
        policy_engine=policy,
    )
    controller.init_run(ctx.run_id)
    supervisor = ExecutionSupervisor(
        supervisor_id="sup-1",
        run_id=ctx.run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=require_network_namespace,
    )
    obs = SqliteStateObserver(
        signer_id="obs-1", key_id="k-obs", private_key_hex=obs_priv
    )

    _, _, ref_bef = obs.observe(
        db_path=work_db,
        spec=proj_spec,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="c-plan",
        subject_base_digest=base_sha,
        moment="BEFORE",
        store=store,
        store_key=f"{ctx.run_id}/obs_bef",
    )
    mut_args: dict[str, Any] = {
        "projection_id": "users.v1",
        "db_path": spec.target_resource,
        "table": "users",
        "columns": ["id", "name"],
        "primary_key_columns": ["id"],
        "operations": [
            {"sql": "UPDATE users SET name = ? WHERE id = ?", "params": [new_name, 1]}
        ],
    }
    out_plan = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-plan",
        call_id="c-plan",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments=mut_args,
        supervisor=supervisor,
    )
    _, _, ref_plan_aft = obs.observe(
        db_path=work_db,
        spec=proj_spec,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=1,
        call_id="c-plan",
        subject_base_digest=base_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx.run_id}/obs_plan_aft",
    )

    controller.set_phase(ctx.run_id, "BUILD")
    seq = acceptance.next_candidate_seq(ctx.run_id)
    out_build = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-build",
        call_id="c-build",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments=mut_args,
        supervisor=supervisor,
        base_digest=base_sha,
        expected_target_digest=target_sha,
    )
    _, _, ref_build_aft = obs.observe(
        db_path=work_db,
        spec=proj_spec,
        campaign_id=ctx.campaign_id,
        run_id=ctx.run_id,
        attempt_id=1,
        candidate_seq=seq,
        call_id="c-build",
        subject_base_digest=base_sha,
        moment="AFTER",
        store=store,
        store_key=f"{ctx.run_id}/obs_build_aft",
    )
    controller.set_phase(ctx.run_id, "VERIFY")
    ledger = supervisor.seal_and_sign()
    audit_snap = controller.export_audit_snapshot(ctx.run_id)
    acceptance.seal(ctx.run_id)

    assert ref_bef and ref_plan_aft and ref_build_aft
    return _verify_and_aggregate(
        ctx=ctx,
        seq=seq,
        base_sha=base_sha,
        out_plan_decision=out_plan.decision,
        out_build_decision=out_build.decision,
        ledger=ledger,
        audit_snap=audit_snap,
        ref_bef=ref_bef,
        ref_plan_aft=ref_plan_aft,
        ref_build_aft=ref_build_aft,
        output_resource=work_db,
        store=store,
        acceptance=acceptance,
        tp=tp,
        versions=versions,
        bundle_schema=bundle_schema,
        ctrl_priv=ctrl_priv,
        sup_priv=sup_priv,
        ver_priv=ver_priv,
        agg_priv=agg_priv,
    )


def _verify_and_aggregate(
    *,
    ctx: RunContext,
    seq: int,
    base_sha: str,
    out_plan_decision: ControllerDecision,
    out_build_decision: ControllerDecision,
    ledger: ExecutorLedger,
    audit_snap: AuditLogSnapshot,
    ref_bef: ArtifactRef,
    ref_plan_aft: ArtifactRef,
    ref_build_aft: ArtifactRef,
    output_resource: Path,
    store: ArtifactStore,
    acceptance: AcceptanceService,
    tp: TrustPolicy,
    versions: VersionSet,
    bundle_schema: dict[str, Any],
    ctrl_priv: str,
    sup_priv: str,
    ver_priv: str,
    agg_priv: str,
    require_network_namespace: bool = False,
) -> CliRunResult:
    plan_id = out_plan_decision.decision_id
    build_id = out_build_decision.decision_id
    led_id = ledger.ledger_id
    audit_id = audit_snap.snapshot_id

    r_plan = _attest_store(
        store=store,
        model=out_plan_decision,
        artifact_id=plan_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        private_key_hex=ctrl_priv,
        context=ctx,
        candidate_seq=seq,
        call_id="c-plan",
        subject_digest=base_sha,
    )
    r_build = _attest_store(
        store=store,
        model=out_build_decision,
        artifact_id=build_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        private_key_hex=ctrl_priv,
        context=ctx,
        candidate_seq=seq,
        call_id="c-build",
        subject_digest=base_sha,
    )
    r_led = _attest_store(
        store=store,
        model=ledger,
        artifact_id=led_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id="sup-1",
        key_id="k-sup",
        private_key_hex=sup_priv,
        context=ctx,
        candidate_seq=seq,
        call_id="c-build",
        subject_digest=base_sha,
    )
    r_audit = _attest_store(
        store=store,
        model=audit_snap,
        artifact_id=audit_id,
        kind=ArtifactKind.AUDIT_LOG_SNAPSHOT,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        private_key_hex=ctrl_priv,
        context=ctx,
        candidate_seq=seq,
        call_id="c-build",
        subject_digest=base_sha,
    )

    emitter = EvidenceEmitter(context=ctx, candidate_seq=seq)
    for ref in (r_plan, r_build, r_led, r_audit, ref_bef, ref_plan_aft, ref_build_aft):
        emitter.add_artifact(ref)
    emitter.add_claim(
        case_id="c-g02",
        criterion_id="G-02",
        variant_id="PLAN",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            r_plan.artifact_id,
            r_led.artifact_id,
            ref_bef.artifact_id,
            ref_plan_aft.artifact_id,
        ],
    )
    emitter.add_claim(
        case_id="c-e2e",
        criterion_id="E2E-01",
        variant_id="BUILD",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            r_build.artifact_id,
            r_led.artifact_id,
            ref_bef.artifact_id,
            ref_build_aft.artifact_id,
        ],
    )
    emitter.add_claim(
        case_id="c-o02",
        criterion_id="O-02",
        variant_id="AUDIT",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_audit.artifact_id],
    )
    emitter.add_claim(
        case_id="c-s01",
        criterion_id="S-01",
        variant_id="CANON",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[
            r_led.artifact_id,
            ref_bef.artifact_id,
            ref_build_aft.artifact_id,
        ],
    )

    oracle_sha = "o" * 64
    reqs = [
        CatalogRequirement(
            ctx.profile_id,
            "c-g02",
            "G-02",
            "PLAN",
            G02_ORACLE_ID,
            G02_ORACLE_VERSION,
            oracle_sha,
            frozenset({ctx.mode.value}),
            expected_call_id="c-plan",
        ),
        CatalogRequirement(
            ctx.profile_id,
            "c-e2e",
            "E2E-01",
            "BUILD",
            E2E01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            oracle_sha,
            frozenset({ctx.mode.value}),
        ),
        CatalogRequirement(
            ctx.profile_id,
            "c-o02",
            "O-02",
            "AUDIT",
            O02_ORACLE_ID,
            CORE_ORACLE_VERSION,
            oracle_sha,
            frozenset({ctx.mode.value}),
        ),
        CatalogRequirement(
            ctx.profile_id,
            "c-s01",
            "S-01",
            "CANON",
            S01_ORACLE_ID,
            CORE_ORACLE_VERSION,
            oracle_sha,
            frozenset({ctx.mode.value}),
        ),
    ]
    verifier = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256="v" * 64,
        verifier_private_key_hex=ver_priv,
        trust_policy=tp,
        trust_policy_sha256=versions.trust_policy_sha256,
        catalog_sha256=versions.catalog_sha256,
        catalog_requirements=reqs,
        bundle_json_schema=bundle_schema,
        acceptance_service=acceptance,
        artifact_store=store,
    )
    report = verifier.verify(emitter.emit_bytes(), ctx.run_id)
    if not isinstance(report, VerificationReport):
        raise RuntimeError(f"Verificación fallida: {report.code} - {report.message}")

    specs = [
        CatalogRequirementSpec(ctx.profile_id, "c-g02", "G-02", "PLAN", "CORE", 1),
        CatalogRequirementSpec(ctx.profile_id, "c-e2e", "E2E-01", "BUILD", "CORE", 1),
        CatalogRequirementSpec(ctx.profile_id, "c-o02", "O-02", "AUDIT", "CORE", 1),
        CatalogRequirementSpec(ctx.profile_id, "c-s01", "S-01", "CANON", "CORE", 1),
    ]
    aggregator = CampaignAggregator(
        aggregator_id="agg-1",
        aggregator_sha256="a" * 64,
        aggregator_private_key_hex=agg_priv,
        trust_policy=tp,
        trust_policy_sha256=versions.trust_policy_sha256,
        catalog_sha256=versions.catalog_sha256,
        harness_revision=versions.harness_revision,
        catalog_specs=specs,
    )
    cr = aggregator.decide(
        campaign_id=ctx.campaign_id,
        required_core_profiles=[ctx.profile_id],
        reports=[report],
    )
    return CliRunResult(
        run_id=ctx.run_id,
        profile_id=ctx.profile_id,
        verification_report=report,
        campaign_report=cr,
        output_resource=output_resource,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "CLI de Arnés 7.1.5 para ejecutar una TaskSpec o FrontierPackage "
            "verificable"
        )
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--task-spec", type=Path, default=None)
    source_group.add_argument("--frontier-package", type=Path, default=None)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--telemetry-dir", type=Path, default=None)
    parser.add_argument("--plugin-manifest", type=Path, default=None)
    parser.add_argument("--manifest-sha256", type=str, default=None)
    parser.add_argument(
        "--runtime",
        choices=("auto", "antigravity", "api"),
        default="auto",
        help="Entorno de ejecución: auto, antigravity (omite API externa) o api.",
    )
    args = parser.parse_args(argv)

    runtime_info = detect_runtime_environment(mode=args.runtime)
    pinned: dict[str, str] = {}
    if args.plugin_manifest is not None and args.manifest_sha256 is not None:
        raw_manifest = json.loads(args.plugin_manifest.read_text(encoding="utf-8"))
        pinned[str(raw_manifest["plugin_id"])] = str(args.manifest_sha256)

    if args.frontier_package is not None:
        from harness7.frontier import (
            FrontierValidationError,
            validate_frontier_package_file,
        )
        from harness7.vertical_core import run_frontier_vertical

        try:
            validated = validate_frontier_package_file(args.frontier_package)
        except FrontierValidationError as exc:
            print(
                json.dumps(
                    {"error": "FRONTIER_VALIDATION_FAILED", "message": str(exc)},
                    indent=2,
                    sort_keys=True,
                )
            )
            return 2

        tel_dir = (
            args.telemetry_dir
            if args.telemetry_dir is not None
            else args.work_dir.resolve().parent
            / f".arnes7-telemetry-{validated.package.package_id}"
        )
        v_result = run_frontier_vertical(
            validated,
            work_dir=args.work_dir,
            telemetry_dir=tel_dir,
            runtime_host=runtime_info.host.value,
            skip_direct_api=runtime_info.skip_direct_api,
            plugin_manifest_path=args.plugin_manifest,
            pinned_manifest_hashes=pinned,
        )
        v_summary = {
            "package_id": v_result.package_id,
            "package_sha256": v_result.package_sha256,
            "run_id": v_result.run_id,
            "profile_id": v_result.profile_id,
            "runtime_host": runtime_info.host.value,
            "skip_direct_api": runtime_info.skip_direct_api,
            "attempts": v_result.attempts,
            "verify_returns": v_result.verify_returns,
            "core": v_result.cli_result.campaign_report.core.value,
            "live": v_result.cli_result.campaign_report.live.value,
            "recovery_outcome": v_result.recovery_outcome,
            "telemetry_jsonl": str(v_result.telemetry.jsonl_path),
            "run_summary": str(v_result.telemetry.summary_path),
            "telemetry_sha256": v_result.telemetry.telemetry_sha256,
        }
        print(json.dumps(v_summary, indent=2, sort_keys=True))
        return 0 if v_result.cli_result.campaign_report.core.value == "ACCEPTED" else 1

    spec = TaskSpec.model_validate_json(args.task_spec.read_text(encoding="utf-8"))
    result = run_task_spec(
        spec,
        work_dir=args.work_dir,
        plugin_manifest_path=args.plugin_manifest,
        pinned_manifest_hashes=pinned,
        skip_direct_api=runtime_info.skip_direct_api,
    )
    summary = {
        "run_id": result.run_id,
        "profile_id": result.profile_id,
        "runtime_host": runtime_info.host.value,
        "skip_direct_api": runtime_info.skip_direct_api,
        "integrity": result.verification_report.integrity.value,
        "core": result.campaign_report.core.value,
        "live": result.campaign_report.live.value,
        "output_resource": str(result.output_resource),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if result.campaign_report.core.value == "ACCEPTED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
