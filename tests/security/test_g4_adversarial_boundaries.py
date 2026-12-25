from __future__ import annotations

import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.exceptions import Unresolvable

from harness7.acceptance import AcceptanceService
from harness7.contracts import (
    ArtifactKind,
    DataClass,
    ExecutionMode,
    FailureStage,
    FileSubject,
    IngestionLimits,
    RunContext,
    SignerEntry,
    SignerRole,
    TrustPolicy,
    VerificationFailure,
    VersionSet,
)
from harness7.controller import ControllerError, HarnessController
from harness7.crypto import (
    CryptoError,
    canonical_json_bytes,
    generate_ed25519_keypair_hex,
    sha256_hex,
    strict_json_loads,
    utc_now_z,
)
from harness7.policy import PolicyEngine, ToolSpec
from harness7.store import ArtifactStore
from harness7.supervisor import ExecutionSupervisor
from harness7.verifier import SemanticVerifier
from scripts.gen_schemas import generate_schemas


def _build_verifier_fixture(
    tmp_path: Path,
    *,
    max_bundle_bytes: int = 65536,
    max_json_depth: int = 32,
) -> tuple[SemanticVerifier, str, Path]:
    schemas_dir = tmp_path / "schemas"
    generate_schemas(schemas_dir)
    bundle_schema = json.loads(
        (schemas_dir / "evidencebundle-2.0.0.schema.json").read_text(encoding="utf-8")
    )
    ver_priv, ver_pub = generate_ed25519_keypair_hex()
    tp = TrustPolicy(
        policy_id="tp-g4-adversarial",
        allowed_stores=["default"],
        ingestion_limits=IngestionLimits(
            max_bundle_bytes=max_bundle_bytes,
            max_json_depth=max_json_depth,
            max_array_items=10_000,
        ),
        signers=[
            SignerEntry(
                signer_id="ver-g4",
                key_id="k-ver-g4",
                role=SignerRole.TRUSTED_VERIFIER,
                public_key_hex=ver_pub,
                allowed_artifact_kinds=[
                    ArtifactKind.VERIFICATION_REPORT,
                    ArtifactKind.VERIFICATION_FAILURE,
                ],
                valid_from="2026-01-01T00:00:00Z",
            )
        ],
    )
    trust_sha = sha256_hex(canonical_json_bytes(json.loads(tp.model_dump_json())))
    versions = VersionSet(
        policy_sha256="p" * 64,
        catalog_sha256="c" * 64,
        trust_policy_sha256=trust_sha,
        fixtures_sha256="f" * 64,
        suite_sha256="s" * 64,
        harness_revision="rev-7.1.5",
    )
    store_dir = tmp_path / "artifacts"
    store = ArtifactStore(store_dir)
    acceptance = AcceptanceService(tmp_path / "acceptance.db")
    acceptance.register_campaign("camp-g4", versions, ["files-json"])
    run_id = "run-g4-1"
    ctx = RunContext(
        campaign_id="camp-g4",
        run_id=run_id,
        task_id="task-g4",
        trace_id="trace-g4",
        attempt_id=1,
        application_id="files-app",
        profile_id="files-json",
        variant_ids=["PLAN", "BUILD"],
        environment="g4-adversarial",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        subject=FileSubject(
            resource_id="res-1",
            base_digest="a" * 64,
            content_type="application/json",
        ),
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx)
    acceptance.start(run_id)
    acceptance.seal(run_id)

    verifier = SemanticVerifier(
        verifier_id="ver-g4",
        verifier_sha256="v" * 64,
        verifier_private_key_hex=ver_priv,
        trust_policy=tp,
        trust_policy_sha256=trust_sha,
        catalog_sha256=versions.catalog_sha256,
        catalog_requirements=[],
        bundle_json_schema=bundle_schema,
        acceptance_service=acceptance,
        artifact_store=store,
    )
    return verifier, run_id, store_dir


def _make_exact_size_json_bytes(target_bytes: int) -> bytes:
    prefix = b'{"pad":"'
    suffix = b'"}'
    pad_len = target_bytes - len(prefix) - len(suffix)
    assert pad_len >= 0
    payload = prefix + (b"x" * pad_len) + suffix
    assert len(payload) == target_bytes
    return payload


def _make_nested_json_bytes(target_depth: int) -> bytes:
    """
    Construye un objeto JSON cuya profundidad medida por
    `_measure_json_depth_and_items` es exactamente `target_depth`.
    Un valor escalar en raíz tiene profundidad 1; `{"a": 1}` tiene profundidad 2.
    """
    assert target_depth >= 2
    node: Any = 1
    for _ in range(target_depth - 1):
        node = {"a": node}
    return json.dumps(node, separators=(",", ":")).encode("utf-8")


def test_g4_c01_exact_byte_boundaries_65535_65536_65537(tmp_path: Path) -> None:
    """
    G4-C01: Fronteras exactas de tamaño de payload (65535, 65536 y 65537 bytes)
    sobre max_bundle_bytes=65536, sin efectos laterales en el store.
    """
    verifier, run_id, store_dir = _build_verifier_fixture(
        tmp_path, max_bundle_bytes=65536, max_json_depth=32
    )
    before_files = sorted(store_dir.rglob("*"))

    res_65535 = verifier.verify(_make_exact_size_json_bytes(65535), run_id)
    assert isinstance(res_65535, VerificationFailure)
    assert res_65535.code != "BUNDLE_TOO_LARGE"
    assert res_65535.stage == FailureStage.SCHEMA

    res_65536 = verifier.verify(_make_exact_size_json_bytes(65536), run_id)
    assert isinstance(res_65536, VerificationFailure)
    assert res_65536.code != "BUNDLE_TOO_LARGE"
    assert res_65536.stage == FailureStage.SCHEMA

    res_65537 = verifier.verify(_make_exact_size_json_bytes(65537), run_id)
    assert isinstance(res_65537, VerificationFailure)
    assert res_65537.stage == FailureStage.INGEST
    assert res_65537.code == "BUNDLE_TOO_LARGE"

    assert sorted(store_dir.rglob("*")) == before_files


def test_g4_c01_exact_json_depth_boundaries_31_32_33(tmp_path: Path) -> None:
    """
    G4-C01: Fronteras exactas de profundidad JSON (31, 32 y 33) sobre
    max_json_depth=32.
    """
    verifier, run_id, _ = _build_verifier_fixture(
        tmp_path, max_bundle_bytes=65536, max_json_depth=32
    )

    res_31 = verifier.verify(_make_nested_json_bytes(31), run_id)
    assert isinstance(res_31, VerificationFailure)
    assert res_31.code != "COMPLEXITY_LIMIT_EXCEEDED"
    assert res_31.stage == FailureStage.SCHEMA

    res_32 = verifier.verify(_make_nested_json_bytes(32), run_id)
    assert isinstance(res_32, VerificationFailure)
    assert res_32.code != "COMPLEXITY_LIMIT_EXCEEDED"
    assert res_32.stage == FailureStage.SCHEMA

    res_33 = verifier.verify(_make_nested_json_bytes(33), run_id)
    assert isinstance(res_33, VerificationFailure)
    assert res_33.stage == FailureStage.INGEST
    assert res_33.code == "COMPLEXITY_LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    "raw_payload",
    [
        b'{"v": NaN}',
        b'{"v": Infinity}',
        b'{"v": -Infinity}',
        b'{"a": 1, "a": 2}',
        b"\xff\xfe\xfd",
        b'{"ctrl": "\x00\x01\x1f"}',
    ],
)
def test_g4_c02_rejects_nan_infinity_duplicates_and_malformed_unicode(
    tmp_path: Path, raw_payload: bytes
) -> None:
    """
    G4-C02: Rechazo cerrado de NaN, Infinity, -Infinity, claves duplicadas,
    bytes UTF-8 inválidos y caracteres de control sin escapar.
    """
    verifier, run_id, store_dir = _build_verifier_fixture(tmp_path)
    before_files = sorted(store_dir.rglob("*"))

    with pytest.raises((CryptoError, UnicodeDecodeError, json.JSONDecodeError)):
        strict_json_loads(raw_payload)

    res = verifier.verify(raw_payload, run_id)
    assert isinstance(res, VerificationFailure)
    assert res.stage == FailureStage.INGEST
    assert res.code == "INVALID_JSON"
    assert sorted(store_dir.rglob("*")) == before_files


def test_g4_c03_c04_blocks_external_ref_without_network_or_side_effects(
    tmp_path: Path,
) -> None:
    """
    G4-C03 / G4-C04: Rechazo de `$ref` externo sin tráfico de red hacia el
    servidor trampa local y sin efectos laterales en disco.
    """
    hits = {"count": 0}

    class _TrapHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits["count"] += 1
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"type": "object"}')

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _TrapHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # 1. Payload con $ref remoto en SemanticVerifier -> falla cerrado en SCHEMA
        verifier, run_id, store_dir = _build_verifier_fixture(tmp_path)
        before_files = sorted(store_dir.rglob("*"))
        evil_payload = json.dumps(
            {"$ref": f"http://127.0.0.1:{port}/remote.schema.json"}
        ).encode("utf-8")
        res = verifier.verify(evil_payload, run_id)
        assert isinstance(res, VerificationFailure)
        assert res.stage == FailureStage.SCHEMA
        assert sorted(store_dir.rglob("*")) == before_files

        # 2. Esquema con $ref remoto evaluado con Registry sin red -> Unresolvable
        evil_schema = {"$ref": f"http://127.0.0.1:{port}/remote.schema.json"}
        validator = Draft202012Validator(evil_schema, registry=Registry())
        with pytest.raises(Unresolvable):
            validator.validate({"hello": "world"})
    finally:
        server.shutdown()
        server.server_close()

    assert hits["count"] == 0


def test_g4_c03_c05_invalid_transitions_policy_loop_unauthorized_tool_and_seeded_fuzz(
    tmp_path: Path,
) -> None:
    """
    G4-C03 / G4-C05: Transiciones inválidas de fase, allowlist de herramientas,
    bloqueo por POLICY_LOOP y corpus fuzz con semilla fija reproducible.
    """
    ctrl_priv, _ = generate_ed25519_keypair_hex()
    sup_priv, _ = generate_ed25519_keypair_hex()
    acceptance = AcceptanceService(tmp_path / "acc.db")
    versions = VersionSet(
        policy_sha256="p" * 64,
        catalog_sha256="c" * 64,
        trust_policy_sha256="t" * 64,
        fixtures_sha256="f" * 64,
        suite_sha256="s" * 64,
        harness_revision="rev-7.1.5",
    )
    acceptance.register_campaign("camp-g4-ctrl", versions, ["files-json"])
    run_id = "run-g4-ctrl-1"
    ctx = RunContext(
        campaign_id="camp-g4-ctrl",
        run_id=run_id,
        task_id="task-g4-ctrl",
        trace_id="trace-g4-ctrl",
        attempt_id=1,
        application_id="files-app",
        profile_id="files-json",
        variant_ids=["PLAN", "BUILD"],
        environment="g4-adversarial",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        subject=FileSubject(
            resource_id="cfg.json",
            base_digest="a" * 64,
            content_type="application/json",
        ),
        versions=versions,
        created_at=utc_now_z(),
    )
    acceptance.plan_run(ctx)

    ws_dir = tmp_path / "ws"
    verify_tmp = tmp_path / "verify_tmp"
    ws_dir.mkdir(parents=True, exist_ok=True)
    verify_tmp.mkdir(parents=True, exist_ok=True)

    policy = PolicyEngine(
        policy_sha256=versions.policy_sha256,
        registered_tools={
            ("file.read", "1.0.0"): ToolSpec(
                name="file.read",
                version="1.0.0",
                application_id="files-app",
                operation="READ",
                resource_class="FILE",
                idempotent=True,
                allowed_phases=frozenset({"PLAN", "BUILD", "VERIFY"}),
            )
        },
        workspace_root=ws_dir,
        build_write_whitelist=frozenset({"cfg.json"}),
        verify_temp_dir=verify_tmp,
        allowed_db_projections=frozenset(),
    )
    controller = HarnessController(
        db_path=tmp_path / "ctrl.db",
        controller_private_key_hex=ctrl_priv,
        acceptance_service=acceptance,
        policy_engine=policy,
    )
    controller.init_run(run_id)
    supervisor = ExecutionSupervisor(
        supervisor_id="sup-g4",
        run_id=run_id,
        attempt_id=1,
        private_key_hex=sup_priv,
        require_network_namespace=False,
    )

    # 1. Transición inválida: PLAN -> VERIFY (saltándose BUILD)
    with pytest.raises(ControllerError):
        controller.set_phase(run_id, "VERIFY")

    # 2. Herramienta no autorizada en PLAN -> 3 denegaciones activan POLICY_LOOP / STUCK
    before_ws = sorted(ws_dir.rglob("*"))
    for step_idx in range(1, 4):
        outcome = controller.execute_tool_call(
            run_id=run_id,
            step_id=f"s-{step_idx}",
            call_id=f"c-{step_idx}",
            tool_name="shell.exec",
            tool_version="1.0.0",
            arguments={"cmd": "rm -rf /"},
            supervisor=supervisor,
        )
        assert outcome.executed is False
        assert outcome.decision.decision == "DENY"

    assert sorted(ws_dir.rglob("*")) == before_ws
    runtime = controller.export_runtime_snapshot(run_id)
    assert runtime.phase == "STUCK"
    assert runtime.stuck_reason == "POLICY_LOOP"

    # 3. Fuzzing determinista con semilla fija reproducible (G4-C05)
    verifier, v_run_id, v_store_dir = _build_verifier_fixture(tmp_path / "fuzz")
    before_files = sorted(v_store_dir.rglob("*"))

    rng = random.Random(20261223)
    observed_codes: list[str] = []
    for _ in range(25):
        kind = rng.choice(["bytes", "nested", "bad_json", "wrong_schema"])
        if kind == "bytes":
            raw = bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 64)))
        elif kind == "nested":
            raw = _make_nested_json_bytes(rng.randint(33, 40))
        elif kind == "bad_json":
            raw = rng.choice([b'{"x": NaN}', b'{"k":1,"k":2}', b"{unclosed"])
        else:
            raw = json.dumps(
                {"unexpected": rng.randint(0, 9999), "seed": 20261223}
            ).encode("utf-8")
        res = verifier.verify(raw, v_run_id)
        assert isinstance(res, VerificationFailure)
        observed_codes.append(res.code)

    assert len(observed_codes) == 25
    assert sorted(v_store_dir.rglob("*")) == before_files
