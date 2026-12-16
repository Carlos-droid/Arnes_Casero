from __future__ import annotations

import json
from pathlib import Path

from evals.benchmarks.orchestrate_ab_suite import (
    DEFAULT_GOAL,
    run_benchmark_suite,
)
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
    assert "window.__HARNESS_SCENE_STATE__" in DEFAULT_GOAL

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
    assert "| `arnes7` |" in summary_md.read_text(encoding="utf-8")
