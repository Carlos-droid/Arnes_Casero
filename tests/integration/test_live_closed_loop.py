from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from harness7.adapters.llm_remote import RemoteLLMConfig
from harness7.aggregator import CampaignAggregator, CatalogRequirementSpec
from harness7.cli import main as cli_main
from harness7.cli import run_task_spec
from harness7.contracts import (
    ArtifactKind,
    DataClass,
    ExecutionMode,
    IntegrityStatus,
    LevelDecision,
    SignerEntry,
    SignerRole,
    TaskSpec,
    TrustPolicy,
)
from harness7.crypto import generate_ed25519_keypair_hex, sha256_hex
from harness7.live_agent import DirectApiBlockedError
from plugins.animation.live_runner import LiveAnimationRunner
from plugins.animation.renderers.canvas2d import render_canvas2d_html
from plugins.animation.schema import SceneSpec

MANIFEST_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "plugins"
    / "animation"
    / "manifest.json"
)


def test_live_closed_loop_repairs_from_verify_feedback_and_achieves_live_accepted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Prueba de integración real sin mocks (HTTPServer local + Playwright + T08):
    - Turno PLAN: LLM devuelve SceneSpec JSON válido (AN-01).
    - Intento 1 BUILD: LLM devuelve HTML sin SAMPLES y con CSP falso -> VERIFY
      detecta AN-02 NO_EVIDENCE y retorna a BUILD con feedback estructurado.
    - Intento 2 BUILD: LLM recibe feedback y devuelve HTML con SAMPLES y CSP de
      relleno -> seal_html_csp sella SHA-256 -> AN-02..AN-05 pasan 4/4!
    - CampaignAggregator emite CampaignReport con CORE=ACCEPTED y LIVE=ACCEPTED.
    """
    monkeypatch.setenv("TEST_LIVE_LOOP_KEY", "sk-live-loop-test")

    valid_html = render_canvas2d_html(SceneSpec()).html
    # Simulamos que el LLM puso un hash CSP de relleno (seal_html_csp lo corrige)
    valid_html_with_dummy_csp = valid_html.replace("'sha256-", "'sha256-DUMMY", 1)
    broken_html_attempt1 = (
        "<!DOCTYPE html><html><head>"
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
        "</head><body>"
        '<button id="play">Play</button><button id="pause">Pause</button>'
        '<button id="reset">Reset</button>'
        "<script>const SAMPLES = [];</script>"
        "</body></html>"
    )

    received_prompts: list[str] = []
    call_counter = {"n": 0}

    class _LoopHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            req_body = json.loads(self.rfile.read(length).decode("utf-8"))
            user_msg = str(req_body["messages"][-1]["content"])
            received_prompts.append(user_msg)
            call_counter["n"] += 1
            n = call_counter["n"]

            if n == 1:
                # Fase PLAN -> SceneSpec JSON válido
                content = SceneSpec().model_dump_json()
            elif n == 2:
                # Intento 1 BUILD -> HTML defectuoso (sin SAMPLES)
                content = f"```html\n{broken_html_attempt1}\n```"
            else:
                # Intento 2 BUILD -> HTML válido tras recibir feedback de VERIFY
                content = f"```html\n{valid_html_with_dummy_csp}\n```"

            resp_body = json.dumps(
                {
                    "model": "deepseek-chat",
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 200},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _LoopHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        manifest_sha = sha256_hex(MANIFEST_PATH.read_bytes())
        runner = LiveAnimationRunner(
            llm_config=RemoteLLMConfig(
                model="deepseek/deepseek-chat",
                api_base=f"http://127.0.0.1:{port}/v1",
                api_key_env="TEST_LIVE_LOOP_KEY",
                timeout_seconds=10.0,
            ),
            plugin_manifest_path=MANIFEST_PATH,
            pinned_manifest_sha256=manifest_sha,
            max_attempts=3,
            require_network_namespace=False,
        )
        res = runner.run(
            campaign_id="camp-live-loop",
            run_id="run-live-loop-1",
            goal="Genera bouncing_ball.html en unidades SI",
            work_dir=tmp_path / "live_work",
            data_class=DataClass.INTERNAL,
        )
    finally:
        server.shutdown()
        server.server_close()

    # 1. Verificación del bucle cerrado: 2 intentos, 1 retorno VERIFY -> BUILD
    assert res.passed_all is True
    assert res.attempts == 2
    assert res.verify_returns == 1
    assert res.an02_verdict == "PASS"
    assert res.an03_verdict == "PASS"
    assert res.an04_verdict == "PASS"
    assert res.an05_verdict == "PASS"
    assert res.total_prompt_tokens == 300
    assert res.total_completion_tokens == 600
    assert "AN-02" in received_prompts[2]

    # 2. VerificationReport emitido en modo LIVE_REMOTE y válido
    assert res.verification_report is not None
    assert res.verification_report.mode == ExecutionMode.LIVE_REMOTE
    assert res.verification_report.integrity == IntegrityStatus.VALID

    # 3. CampaignAggregator acredita CORE=ACCEPTED y LIVE=ACCEPTED
    agg_priv, agg_pub = generate_ed25519_keypair_hex()
    tp_with_agg = TrustPolicy(
        policy_id=res.trust_policy.policy_id,
        allowed_stores=res.trust_policy.allowed_stores,
        ingestion_limits=res.trust_policy.ingestion_limits,
        signers=[
            *res.trust_policy.signers,
            SignerEntry(
                signer_id="agg-live",
                key_id="k-agg-live",
                role=SignerRole.CAMPAIGN_AGGREGATOR,
                public_key_hex=agg_pub,
                allowed_artifact_kinds=[ArtifactKind.CAMPAIGN_REPORT],
                valid_from="2026-01-01T00:00:00Z",
            ),
        ],
    )
    aggregator = CampaignAggregator(
        aggregator_id="agg-live",
        aggregator_sha256="a" * 64,
        aggregator_private_key_hex=agg_priv,
        trust_policy=tp_with_agg,
        trust_policy_sha256=res.trust_policy_sha256,
        catalog_sha256=res.catalog_sha256,
        harness_revision="rev-7.1.5",
        catalog_specs=[
            CatalogRequirementSpec(
                "animation", "c-live-e2e", "E2E-01", "LIVE", "CORE", 1
            ),
            CatalogRequirementSpec(
                "animation", "c-live-o02", "O-02", "LIVE", "CORE", 1
            ),
            CatalogRequirementSpec(
                "animation", "c-live-s01", "S-01", "LIVE", "LIVE", 1
            ),
        ],
    )
    cr = aggregator.decide(
        campaign_id="camp-live-loop",
        required_core_profiles=["animation"],
        reports=[res.verification_report],
    )
    assert cr.core == LevelDecision.ACCEPTED
    assert cr.live == LevelDecision.ACCEPTED


def test_runtime_antigravity_skip_direct_api_blocks_all_outbound_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Regresión PRE-04: con `--runtime antigravity` (`skip_direct_api=True`),
    tanto `LiveAnimationRunner` como `run_task_spec` y la CLI deben fallar
    cerrado sin emitir ni una sola petición HTTP saliente.
    """
    monkeypatch.setenv("TEST_LIVE_LOOP_KEY", "sk-should-never-be-called")
    hits = {"count": 0}

    class _TrapHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            hits["count"] += 1
            self.send_response(500)
            self.end_headers()

        def do_GET(self) -> None:
            hits["count"] += 1
            self.send_response(500)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _TrapHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        manifest_sha = sha256_hex(MANIFEST_PATH.read_bytes())
        runner = LiveAnimationRunner(
            llm_config=RemoteLLMConfig(
                model="deepseek/deepseek-chat",
                api_base=f"http://127.0.0.1:{port}/v1",
                api_key_env="TEST_LIVE_LOOP_KEY",
                timeout_seconds=5.0,
            ),
            plugin_manifest_path=MANIFEST_PATH,
            pinned_manifest_sha256=manifest_sha,
            max_attempts=1,
            require_network_namespace=False,
            skip_direct_api=True,
        )
        with pytest.raises(DirectApiBlockedError):
            runner.run(
                campaign_id="camp-blocked",
                run_id="run-blocked-1",
                goal="Genera bouncing_ball.html",
                work_dir=tmp_path / "blocked_runner",
            )

        spec = TaskSpec(
            campaign_id="camp-cli-blocked",
            run_id="run-cli-blocked-1",
            task_id="task-1",
            trace_id="trace-1",
            application_id="files-app",
            profile_id="files-json",
            mode=ExecutionMode.LIVE_REMOTE,
            target_resource="config.json",
        )
        with pytest.raises(DirectApiBlockedError):
            run_task_spec(
                spec,
                work_dir=tmp_path / "blocked_cli_fn",
                skip_direct_api=True,
            )

        spec_path = tmp_path / "task_live.json"
        spec_path.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        with pytest.raises(DirectApiBlockedError):
            cli_main(
                [
                    "--task-spec",
                    str(spec_path),
                    "--work-dir",
                    str(tmp_path / "blocked_cli_main"),
                    "--runtime",
                    "antigravity",
                ]
            )
    finally:
        server.shutdown()
        server.server_close()

    assert hits["count"] == 0
