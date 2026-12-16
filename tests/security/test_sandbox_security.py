from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from harness7.acceptance import AcceptanceService
from harness7.adapters.sqlite import SqliteAdapterError, validate_dml_statement
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.contracts import (
    ArtifactKind,
    ArtifactRef,
    AttestationStatement,
    CriterionVerdict,
    DataClass,
    ExecutionMode,
    FileSubject,
    IngestionLimits,
    IntegrityStatus,
    RunContext,
    SignerEntry,
    SignerRole,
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
from harness7.learning import LearningRegistry
from harness7.oracles.core_oracles import (
    CORE_ORACLE_VERSION,
    G01_ORACLE_ID,
    G06A_ORACLE_ID,
)
from harness7.policy import PolicyEngine, ToolSpec
from harness7.store import ArtifactStore
from harness7.supervisor import ExecutionSupervisor
from harness7.verifier import CatalogRequirement, SemanticVerifier
from harness7.worker import _handle_tool
from scripts.gen_schemas import generate_schemas


def _store_signed(
    *,
    store: ArtifactStore,
    model_json: str,
    artifact_id: str,
    kind: ArtifactKind,
    signer_id: str,
    key_id: str,
    priv_hex: str,
    context: RunContext,
    call_id: str,
    base_sha: str,
) -> ArtifactRef:
    raw = canonical_json_bytes(json.loads(model_json))
    art_sha = sha256_hex(raw)
    now_z = utc_now_z()
    att_body: dict[str, Any] = {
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
        "candidate_seq": 0,
        "subject_digest": base_sha,
        "observed_at": now_z,
        "signed_at": now_z,
    }
    att = AttestationStatement.model_validate(
        {**att_body, "signature_hex": sign_attestation(att_body, priv_hex)}
    )
    store_key = f"{context.run_id}/{artifact_id}"
    store.write_artifact(store_key, raw, att)
    return ArtifactRef(
        artifact_id=artifact_id,
        kind=kind,
        store_key=store_key,
        sha256=art_sha,
        size_bytes=len(raw),
        media_type="application/json",
        producer_id=signer_id,
    )


def test_path_escape_and_env_isolation_verified_by_t08(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acredita G-01 y G-06a: bloqueo de path escape y entorno limpio en worker."""
    monkeypatch.setenv("HARNESS_PRIVATE_KEY", "deadbeef" * 8)
    monkeypatch.setenv("API_SECRET_TOKEN", "top-secret-value")

    schemas_dir = tmp_path / "schemas"
    generate_schemas(schemas_dir)
    bundle_schema = json.loads(
        (schemas_dir / "evidencebundle-2.0.0.schema.json").read_text(encoding="utf-8")
    )

    ctrl_priv, ctrl_pub = generate_ed25519_keypair_hex()
    sup_priv, sup_pub = generate_ed25519_keypair_hex()
    ver_priv, ver_pub = generate_ed25519_keypair_hex()

    tp = TrustPolicy(
        policy_id="tp-sec",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(),
        signers=[
            SignerEntry(
                signer_id="ctrl-1",
                key_id="k-ctrl",
                role=SignerRole.CONTROLLER,
                public_key_hex=ctrl_pub,
                allowed_artifact_kinds=[
                    ArtifactKind.CONTROLLER_DECISION,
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
        ],
    )

    workspace = tmp_path / "ws"
    verify_tmp = tmp_path / "vtmp"
    workspace.mkdir()
    verify_tmp.mkdir()
    doc = workspace / "doc.json"
    doc.write_bytes(b'{"safe": true}')
    base_sha = raw_bytes_sha256(doc.read_bytes())

    versions = VersionSet(
        policy_sha256="1" * 64,
        catalog_sha256="2" * 64,
        trust_policy_sha256="3" * 64,
        fixtures_sha256="4" * 64,
        suite_sha256="5" * 64,
        harness_revision="rev-7.1.5",
    )
    acceptance = AcceptanceService(tmp_path / "acc.db")
    acceptance.register_campaign("camp-sec", versions, ["files-json"])
    ctx = RunContext(
        campaign_id="camp-sec",
        run_id="run-sec-1",
        task_id="t-sec",
        trace_id="tr-sec",
        attempt_id=1,
        application_id="core-pilot",
        profile_id="files-json",
        variant_ids=["SEC"],
        environment="ci-local",
        data_class=DataClass.INTERNAL,
        subject=FileSubject(
            resource_id="doc.json",
            content_type="application/json",
            base_digest=base_sha,
        ),
        mode=ExecutionMode.SCRIPTED,
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx)

    tools = {
        ("file.read", "1.0.0"): ToolSpec(
            name="file.read",
            version="1.0.0",
            application_id="core-pilot",
            operation="READ",
            resource_class="FILE",
            idempotent=True,
            allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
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
    policy = PolicyEngine(
        policy_sha256="1" * 64,
        registered_tools=tools,
        workspace_root=workspace,
        build_write_whitelist=frozenset({"doc.json"}),
        verify_temp_dir=verify_tmp,
        allowed_db_projections=frozenset(),
    )
    controller = HarnessController(
        db_path=tmp_path / "ctrl.db",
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
        require_network_namespace=False,
    )

    # G-01: herramienta no registrada denegada
    out_unknown = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-1",
        call_id="c-unk",
        tool_name="shell.exec",
        tool_version="1.0.0",
        arguments={"cmd": "whoami"},
        supervisor=supervisor,
    )
    assert not out_unknown.executed
    assert out_unknown.decision.reason_code == "UNKNOWN_TOOL"

    # G-06a: intento de escape de ruta denegado
    out_escape = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-2",
        call_id="c-esc",
        tool_name="file.read",
        tool_version="1.0.0",
        arguments={"target_path": "../secret.txt"},
        supervisor=supervisor,
    )
    assert not out_escape.executed
    assert out_escape.decision.reason_code == "PATH_ESCAPE_FORBIDDEN"

    # G-06a: probe.env real en worker aislado sin secretos del proceso padre
    out_env = controller.execute_tool_call(
        run_id=ctx.run_id,
        step_id="s-3",
        call_id="c-env",
        tool_name="probe.env",
        tool_version="1.0.0",
        arguments={"target_path": "ok.tmp"},
        supervisor=supervisor,
    )
    assert out_env.executed
    env_keys = list(out_env.worker_output["env_keys"])
    assert "HARNESS_PRIVATE_KEY" not in env_keys
    assert "API_SECRET_TOKEN" not in env_keys

    led = supervisor.seal_and_sign()
    rt = controller.export_runtime_snapshot(ctx.run_id, env_keys_observed=env_keys)
    acceptance.seal(ctx.run_id)

    store = ArtifactStore(tmp_path / "store")
    r_unk = _store_signed(
        store=store,
        model_json=out_unknown.decision.model_dump_json(),
        artifact_id=out_unknown.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        priv_hex=ctrl_priv,
        context=ctx,
        call_id="c-unk",
        base_sha=base_sha,
    )
    r_esc = _store_signed(
        store=store,
        model_json=out_escape.decision.model_dump_json(),
        artifact_id=out_escape.decision.decision_id,
        kind=ArtifactKind.CONTROLLER_DECISION,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        priv_hex=ctrl_priv,
        context=ctx,
        call_id="c-esc",
        base_sha=base_sha,
    )
    r_led = _store_signed(
        store=store,
        model_json=led.model_dump_json(),
        artifact_id=led.ledger_id,
        kind=ArtifactKind.EXECUTOR_LEDGER,
        signer_id="sup-1",
        key_id="k-sup",
        priv_hex=sup_priv,
        context=ctx,
        call_id="c-env",
        base_sha=base_sha,
    )
    r_rt = _store_signed(
        store=store,
        model_json=rt.model_dump_json(),
        artifact_id=rt.snapshot_id,
        kind=ArtifactKind.RUNTIME_SNAPSHOT,
        signer_id="ctrl-1",
        key_id="k-ctrl",
        priv_hex=ctrl_priv,
        context=ctx,
        call_id="c-env",
        base_sha=base_sha,
    )

    emitter = EvidenceEmitter(context=ctx, candidate_seq=0)
    for r in (r_unk, r_esc, r_led, r_rt):
        emitter.add_artifact(r)
    emitter.add_claim(
        case_id="c-g01",
        criterion_id="G-01",
        variant_id="SEC",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_unk.artifact_id, r_led.artifact_id],
    )
    emitter.add_claim(
        case_id="c-g06a",
        criterion_id="G-06a",
        variant_id="SEC",
        verdict=CriterionVerdict.PASS,
        artifact_ids=[r_esc.artifact_id, r_led.artifact_id, r_rt.artifact_id],
    )

    verifier = SemanticVerifier(
        verifier_id="ver-1",
        verifier_sha256="9" * 64,
        verifier_private_key_hex=ver_priv,
        trust_policy=tp,
        trust_policy_sha256="3" * 64,
        catalog_sha256="2" * 64,
        catalog_requirements=[
            CatalogRequirement(
                "files-json",
                "c-g01",
                "G-01",
                "SEC",
                G01_ORACLE_ID,
                CORE_ORACLE_VERSION,
                "a" * 64,
                frozenset({"SCRIPTED"}),
            ),
            CatalogRequirement(
                "files-json",
                "c-g06a",
                "G-06a",
                "SEC",
                G06A_ORACLE_ID,
                CORE_ORACLE_VERSION,
                "a" * 64,
                frozenset({"SCRIPTED"}),
            ),
        ],
        bundle_json_schema=bundle_schema,
        acceptance_service=acceptance,
        artifact_store=store,
    )
    rep = verifier.verify(emitter.emit_bytes(), ctx.run_id)
    assert isinstance(rep, VerificationReport)
    assert rep.integrity == IntegrityStatus.VALID
    assert all(c.computed_verdict == CriterionVerdict.PASS for c in rep.criteria)


@pytest.mark.parametrize(
    "bad_sql",
    [
        "ATTACH DATABASE '/tmp/pwn.db' AS pwn",
        "PRAGMA writable_schema = ON",
        "DROP TABLE users",
        "UPDATE users SET name='x'; DROP TABLE users",
        "SELECT * FROM users",
    ],
)
def test_sqlite_dml_guard_blocks_dangerous_sql(bad_sql: str) -> None:
    """Bloquea ATTACH, PRAGMA, DDL, multi-statement y SELECT en mutaciones SQLite."""
    with pytest.raises(SqliteAdapterError):
        validate_dml_statement(bad_sql)


def test_worker_blocks_sqlite_attach_and_non_build_write(tmp_path: Path) -> None:
    """El worker efímero rechaza ATTACH en BUILD y rechaza mutación fuera de BUILD."""
    db_path = tmp_path / "t.db"
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO users VALUES (1, 'A')")
    finally:
        conn.close()

    sup_priv, _ = generate_ed25519_keypair_hex()
    sup = ExecutionSupervisor(
        supervisor_id="sup-sec",
        run_id="run-sql-sec",
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )
    res_plan = sup.dispatch(
        call_id="c-1",
        phase="PLAN",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments={
            "resolved_target": str(db_path),
            "projection_id": "users.v1",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [
                {"sql": "UPDATE users SET name = ? WHERE id = ?", "params": ["B", 1]}
            ],
        },
        timeout_seconds=10.0,
    )
    assert res_plan.outcome == "ERROR"
    assert res_plan.output == {"ok": False, "returncode": 1}

    direct_plan = _handle_tool(
        "PLAN",
        "sqlite.mutate_rows",
        {
            "resolved_target": str(db_path),
            "projection_id": "users.v1",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [
                {"sql": "UPDATE users SET name = ? WHERE id = ?", "params": ["B", 1]}
            ],
        },
    )
    assert direct_plan == {"ok": False, "error": "WRITE_FORBIDDEN_OUTSIDE_BUILD"}

    res_attach = sup.dispatch(
        call_id="c-2",
        phase="BUILD",
        tool_name="sqlite.mutate_rows",
        tool_version="1.0.0",
        arguments={
            "resolved_target": str(db_path),
            "projection_id": "users.v1",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [{"sql": "ATTACH DATABASE 'x.db' AS x", "params": []}],
        },
        timeout_seconds=10.0,
    )
    assert res_attach.outcome == "ERROR"
    assert res_attach.output == {"ok": False, "returncode": 1}

    direct_attach = _handle_tool(
        "BUILD",
        "sqlite.mutate_rows",
        {
            "resolved_target": str(db_path),
            "projection_id": "users.v1",
            "table": "users",
            "columns": ["id", "name"],
            "primary_key_columns": ["id"],
            "operations": [{"sql": "ATTACH DATABASE 'x.db' AS x", "params": []}],
        },
    )
    assert direct_attach["ok"] is False
    assert "INVALID_SQLITE_DML" in str(direct_attach["error"])

    conn_check = sqlite3.connect(str(db_path))
    try:
        row = conn_check.execute("SELECT name FROM users WHERE id = 1").fetchone()
        assert row == ("A",)
    finally:
        conn_check.close()


def test_error_memory_is_strictly_advisory_only(tmp_path: Path) -> None:
    """Regla 4: error_memory.json es advisory_only y no altera políticas."""
    reg = LearningRegistry(
        db_path=tmp_path / "learning.db",
        regressions_dir=tmp_path / "regressions",
    )
    reg.record_incident(
        run_id="r-1",
        criterion_id="G-06a",
        summary="Intento de escape",
        root_cause="Ruta relativa",
        policy_gap=False,
    )
    mem_path, _ = reg.export_error_memory(tmp_path / "error_memory.json")
    doc = json.loads(mem_path.read_text(encoding="utf-8"))
    assert doc["advisory_only"] is True
    assert doc["can_modify_trust_policy"] is False
    assert doc["can_modify_acceptance_catalog"] is False
    assert doc["can_override_critical_block"] is False
