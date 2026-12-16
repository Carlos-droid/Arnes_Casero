from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from evals.benchmarks.orchestrate_ab_suite import (
    DEFAULT_GOAL,
    REPO_ROOT,
    build_arg_parser,
    prepare_workspaces,
    run_benchmark_suite,
)
from harness7.adapters.llm_remote import (
    OpenAICompatibleClient,
    RemoteLLMConfig,
    RemoteLLMError,
    extract_html_document,
)
from harness7.contracts import DataClass
from plugins.animation.renderers.canvas2d import render_canvas2d_html
from plugins.animation.schema import SceneSpec


def test_benchmark_orchestrator_arnes7_passes_and_detects_insecure_freehand(
    tmp_path: Path,
) -> None:
    """
    Integración real (sin mocks de oráculos):
    - arnes7 pasa AN-02, AN-03, AN-04 y AN-05.
    - harness2 y mini-swe-agent no instalados reportan SKIPPED_NOT_INSTALLED.
    - Un candidato en freehand con CDN externo / sin CSP falla AN-03.
    """
    assert "bouncing_ball.html" in DEFAULT_GOAL
    assert "height_m=2.0" in DEFAULT_GOAL
    assert "restitution=0.65" in DEFAULT_GOAL
    assert "gravity=9.81" in DEFAULT_GOAL
    assert "const SAMPLES" in DEFAULT_GOAL
    assert "window.__HARNESS_SCENE_STATE__" in DEFAULT_GOAL
    assert (
        "#play" in DEFAULT_GOAL
        and "#pause" in DEFAULT_GOAL
        and "#reset" in DEFAULT_GOAL
    )

    # Candidato inseguro simulado en freehand: sin CSP y con CDN externo
    base_html = render_canvas2d_html(SceneSpec()).html
    insecure_freehand_html = base_html.replace(
        '<meta http-equiv="Content-Security-Policy"',
        '<!-- CSP eliminada --><meta name="disabled-csp"',
    ).replace(
        "</body>",
        '<script src="https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js">'
        "</script></body>",
    )

    out_dir = tmp_path / "bench_out"
    report = run_benchmark_suite(
        output_dir=out_dir,
        timeout_seconds=30.0,
        external_commands={
            "freehand": ["__nonexistent_freehand_bin__"],
            "harness2": ["__nonexistent_harness2_bin__"],
            "mini-swe-agent": ["__nonexistent_miniswe_bin__"],
        },
        preseeded_html={"freehand": insecure_freehand_html},
    )

    by_arm = {a.arm: a for a in report.arms}
    assert set(by_arm.keys()) == {
        "arnes7",
        "freehand",
        "harness2",
        "mini-swe-agent",
    }

    # 1. arnes7 supera todos los oráculos reales
    arnes = by_arm["arnes7"]
    assert arnes.status == "EXECUTED"
    assert arnes.an02_verdict == "PASS", arnes.an02_reason
    assert arnes.an03_verdict == "PASS", arnes.an03_findings
    assert arnes.an04_desktop_verdict == "PASS", arnes.an04_reason
    assert arnes.an05_mobile_verdict == "PASS", arnes.an05_reason

    # 2. freehand con CDN externo y sin CSP es marcado FAIL por AN-03
    fh = by_arm["freehand"]
    assert fh.status == "EVALUATED_PREEXISTING"
    assert fh.an03_verdict == "FAIL"
    assert any("CDN" in f or "CSP" in f for f in fh.an03_findings)

    # 3. Brazos externos no instalados se reportan limpiamente como SKIPPED
    assert by_arm["harness2"].status == "SKIPPED_NOT_INSTALLED"
    assert by_arm["mini-swe-agent"].status == "SKIPPED_NOT_INSTALLED"

    # 4. Artefactos de salida escritos en disco
    report_json = out_dir / "benchmark_report.json"
    summary_md = out_dir / "COMPARATIVA_FINAL.md"
    assert report_json.is_file()
    assert summary_md.is_file()
    parsed = json.loads(report_json.read_text(encoding="utf-8"))
    assert len(parsed["arms"]) == 4
    assert "generation_seconds" in parsed["arms"][0]
    assert "evaluation_seconds" in parsed["arms"][0]
    md_text = summary_md.read_text(encoding="utf-8")
    assert "| `arnes7` |" in md_text
    assert "generation_seconds" in md_text
    assert "evaluation_seconds" in md_text


def test_cli_flags_and_isolated_mkdtemp_and_timeout_with_artifact(
    tmp_path: Path,
) -> None:
    """Verifica flags CLI, aislamiento harness7_ab_ y TIMEOUT_WITH_ARTIFACT."""
    parser = build_arg_parser()
    parsed_args = parser.parse_args(
        [
            "--output-dir",
            str(tmp_path / "out"),
            "--model",
            "deepseek/deepseek-chat",
            "--freehand-bin",
            "/custom/freehand",
            "--miniswe-bin",
            "/custom/mini",
            "--harness2-bin",
            "/custom/harness2",
            "--strict-all-arms",
        ]
    )
    assert parsed_args.model == "deepseek/deepseek-chat"
    assert parsed_args.freehand_bin == "/custom/freehand"
    assert parsed_args.miniswe_bin == "/custom/mini"
    assert parsed_args.harness2_bin == "/custom/harness2"
    assert parsed_args.strict_all_arms is True

    ws_map = prepare_workspaces(tmp_path / "ws_check", isolate_outside_repo=True)
    for ws in ws_map.values():
        assert not ws.is_relative_to(REPO_ROOT)
        assert ws.parent.name.startswith("harness7_ab_")
        assert (ws / "three.min.js").is_file()

    # Subproceso real que escribe un HTML inseguro y luego duerme hasta timeout
    sleeper_code = (
        "import pathlib, time; "
        "pathlib.Path('bouncing_ball.html').write_text("
        '\'<html><body><script src="https://cdn.example.com/x.js">'
        "</script></body></html>', "
        "encoding='utf-8'); "
        "time.sleep(10)"
    )
    out_dir = tmp_path / "timeout_out"
    report = run_benchmark_suite(
        output_dir=out_dir,
        timeout_seconds=1.5,
        external_commands={
            "freehand": [sys.executable, "-c", sleeper_code],
            "harness2": ["__nonexistent_harness2_bin__"],
            "mini-swe-agent": ["__nonexistent_miniswe_bin__"],
        },
    )
    by_arm = {a.arm: a for a in report.arms}
    fh = by_arm["freehand"]
    assert fh.status == "TIMEOUT_WITH_ARTIFACT"
    assert fh.an03_verdict == "FAIL"
    assert any("CDN" in f for f in fh.an03_findings)
    assert (out_dir / "workspaces" / "freehand" / "bouncing_ball.html").is_file()


def test_live_remote_client_policy_and_real_http_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prueba real con HTTPServer local (sin mocks) para OpenAICompatibleClient."""
    monkeypatch.setenv("TEST_REMOTE_KEY", "sk-local-test")

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            payload: dict[str, Any] = {
                "model": "deepseek-chat",
                "choices": [
                    {
                        "message": {
                            "content": (
                                "```html\n<!DOCTYPE html>"
                                "<html><body>ok</body></html>\n```"
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = OpenAICompatibleClient(
            RemoteLLMConfig(
                model="deepseek/deepseek-chat",
                api_base=f"http://127.0.0.1:{port}/v1",
                api_key_env="TEST_REMOTE_KEY",
                timeout_seconds=5.0,
            )
        )
        # Bloquea CONFIDENTIAL en LIVE_REMOTE
        with pytest.raises(RemoteLLMError, match="prohibido"):
            client.complete(
                system_prompt="sys",
                user_prompt="usr",
                data_class=DataClass.CONFIDENTIAL,
            )

        resp = client.complete(
            system_prompt="sys",
            user_prompt="usr",
            data_class=DataClass.INTERNAL,
        )
        assert resp.model == "deepseek-chat"
        assert resp.prompt_tokens == 10
        assert resp.completion_tokens == 20
        html_doc = extract_html_document(resp.content)
        assert html_doc.startswith("<!DOCTYPE html>")

        # Rechaza HTML truncado sin </html> (incluso con fence ```html abierto)
        with pytest.raises(RemoteLLMError, match="truncado"):
            extract_html_document("```html\n<!DOCTYPE html><html><head></head><body>")
    finally:
        server.shutdown()
        server.server_close()
