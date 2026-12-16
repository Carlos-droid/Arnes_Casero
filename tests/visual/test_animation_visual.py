from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal

import pytest
from PIL import Image
from pydantic import ValidationError

from harness7.contracts import CriterionVerdict
from harness7.crypto import generate_ed25519_keypair_hex, verify_attestation
from harness7.store import ArtifactStore
from plugins.animation.oracles import (
    scan_html_security,
    verify_visual_playwright,
)
from plugins.animation.physics import (
    PhysicsSimulationResult,
    TrajectorySample,
    evaluate_an02,
    simulate_bouncing_ball,
)
from plugins.animation.renderers.canvas2d import (
    csp_sha256_token,
    render_canvas2d_html,
)
from plugins.animation.renderers.threejs import (
    THREE_JS_ASSET_PATH,
    render_threejs_html,
)
from plugins.animation.schema import AnimationBrief, SceneSpec


def test_an01_valid_and_invalid_si_specs() -> None:
    """AN-01: SceneSpec y AnimationBrief en SI; rechaza altura negativa y NaN."""
    scene = SceneSpec(
        brief=AnimationBrief(
            height_m=2.0,
            restitution=0.65,
            gravity=9.81,
            duration_s=6.0,
            dt_s=1.0 / 120.0,
            seed=42,
        )
    )
    assert scene.brief.height_m == 2.0
    assert scene.brief.restitution == 0.65

    with pytest.raises(ValidationError):
        AnimationBrief(height_m=-2.0)

    with pytest.raises(ValidationError):
        AnimationBrief(height_m=math.nan)

    with pytest.raises(ValidationError):
        AnimationBrief(restitution=1.0)

    with pytest.raises(ValidationError):
        AnimationBrief(gravity=0.0)


def test_an02_physics_simulation_and_oracle() -> None:
    """AN-02: Pelota desde 2.0m, e=0.65, g=9.81 -> y>=0, h_{k+1}~=e^2*h_k y reposo."""
    scene = SceneSpec(
        brief=AnimationBrief(
            height_m=2.0,
            restitution=0.65,
            gravity=9.81,
            duration_s=6.0,
            dt_s=1.0 / 120.0,
        )
    )
    sim = simulate_bouncing_ball(scene)
    res = evaluate_an02(scene, sim)
    assert res.verdict == CriterionVerdict.PASS
    assert res.impact_count >= 5
    assert res.max_energy_ratio_error < 1e-4
    assert res.ended_at_rest is True
    assert sim.min_y_m >= 0.0

    # Prueba negativa: penetración de suelo
    bad_sim = PhysicsSimulationResult(
        samples=(TrajectorySample(0.0, -0.5, 0.0, False),),
        impact_times_s=(),
        peak_heights_m=(2.0,),
        min_y_m=-0.5,
        ended_at_rest=True,
    )
    bad_res = evaluate_an02(scene, bad_sim)
    assert bad_res.verdict == CriterionVerdict.FAIL


def test_an03_html_csp_security_scanner() -> None:
    """AN-03: HTML pasa CSP estricta; rechaza CDN, eval, on* y script inyectado."""
    scene = SceneSpec()
    c2d = render_canvas2d_html(scene)
    t3d = render_threejs_html(scene)

    assert scan_html_security(c2d.html).verdict == CriterionVerdict.PASS
    assert scan_html_security(t3d.html).verdict == CriterionVerdict.PASS

    # Inyección de script malicioso sin hash autorizado
    injected = c2d.html.replace("</body>", "<script>alert('xss')</script></body>")
    scan_inj = scan_html_security(injected)
    assert scan_inj.verdict == CriterionVerdict.FAIL

    # CDN externo prohibido
    with_cdn = c2d.html.replace(
        "</body>", '<script src="https://cdn.example.com/three.min.js"></script></body>'
    )
    assert scan_html_security(with_cdn).verdict == CriterionVerdict.FAIL

    # Manejador inline on* prohibido
    with_onclick = c2d.html.replace('id="btn-play"', 'id="btn-play" onclick="alert(1)"')
    assert scan_html_security(with_onclick).verdict == CriterionVerdict.FAIL

    # Uso de eval() prohibido
    with_eval = c2d.html.replace('"use strict";', '"use strict"; eval("1+1");')
    assert scan_html_security(with_eval).verdict == CriterionVerdict.FAIL


def test_an03_allows_js_comments_and_local_threejs_with_sha256(
    tmp_path: Path,
) -> None:
    """Regresión AN-03: permite comentarios // y ./three.min.js verificado."""
    script_body = (
        "\n// Comentario de línea normal en JS\n"
        "/* Bloque de comentario */\n"
        "const x = 1 + 1;\n"
    )
    h_tok = csp_sha256_token(script_body)
    csp = (
        f"default-src 'none'; script-src 'self' {h_tok}; "
        "style-src 'unsafe-inline'; img-src data: blob:;"
    )
    html_local_three = (
        "<!DOCTYPE html><html><head>"
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        "</head><body>"
        '<script src="./three.min.js"></script>'
        f"<script>{script_body}</script>"
        "</body></html>"
    )

    # 1. Con three.min.js real verificado por SHA-256 -> PASS
    (tmp_path / "three.min.js").write_bytes(THREE_JS_ASSET_PATH.read_bytes())
    res_ok = scan_html_security(html_local_three, base_dir=tmp_path)
    assert res_ok.verdict == CriterionVerdict.PASS, res_ok.findings

    # 2. Con three.min.js manipulado -> FAIL
    (tmp_path / "three.min.js").write_bytes(b"console.log('tampered');")
    res_tampered = scan_html_security(html_local_three, base_dir=tmp_path)
    assert res_tampered.verdict == CriterionVerdict.FAIL

    # 3. Con escape de ruta ../three.min.js -> FAIL
    html_escape = html_local_three.replace("./three.min.js", "../three.min.js")
    assert scan_html_security(html_escape, base_dir=tmp_path).verdict == (
        CriterionVerdict.FAIL
    )

    # 4. Con protocol-relative //cdn.example.com/... -> FAIL
    html_proto_rel = html_local_three.replace(
        "./three.min.js", "//cdn.example.com/three.min.js"
    )
    assert scan_html_security(html_proto_rel, base_dir=tmp_path).verdict == (
        CriterionVerdict.FAIL
    )

    # 5. Con URL externa en atributo HTML (href / poster) -> FAIL
    html_ext_attr = html_local_three.replace(
        "</head>",
        '<link rel="stylesheet" href="https://cdn.example.com/style.css"></head>',
    )
    assert scan_html_security(html_ext_attr, base_dir=tmp_path).verdict == (
        CriterionVerdict.FAIL
    )

    # 6. HTML truncado con <script> sin cerrar -> FAIL
    truncated_html = (
        "<!DOCTYPE html><html><head>"
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        "</head><body><script>const x = 1;"
    )
    res_trunc = scan_html_security(truncated_html)
    assert res_trunc.verdict == CriterionVerdict.FAIL
    assert any("sin cerrar" in f for f in res_trunc.findings)

    # 7. Meta CSP fuera de <head> -> FAIL
    csp_outside_head = (
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        "<!DOCTYPE html><html><head></head><body></body></html>"
    )
    res_out = scan_html_security(csp_outside_head)
    assert res_out.verdict == CriterionVerdict.FAIL
    assert any("<head>" in f for f in res_out.findings)


@pytest.mark.parametrize("renderer", ["canvas2d", "threejs"])
@pytest.mark.parametrize(
    ("viewport_w", "viewport_h", "criterion_tag"),
    [
        (1280, 720, "an04_desktop"),
        (390, 844, "an05_mobile"),
    ],
)
def test_an04_and_an05_playwright_visual_verification(
    tmp_path: Path,
    renderer: Literal["canvas2d", "threejs"],
    viewport_w: int,
    viewport_h: int,
    criterion_tag: str,
) -> None:
    """AN-04 (1280x720) y AN-05 (390x844): verificación visual real en Playwright."""
    scene = SceneSpec()
    rendered = (
        render_canvas2d_html(scene)
        if renderer == "canvas2d"
        else render_threejs_html(scene)
    )
    html_file = tmp_path / f"scene_{renderer}.html"
    html_file.write_text(rendered.html, encoding="utf-8")

    obs_priv, obs_pub = generate_ed25519_keypair_hex()
    store = ArtifactStore(tmp_path / "artifacts")
    shot_path = tmp_path / "shots" / f"{renderer}_{criterion_tag}.png"

    res = verify_visual_playwright(
        html_path=html_file,
        renderer=renderer,
        viewport_width=viewport_w,
        viewport_height=viewport_h,
        screenshot_path=shot_path,
        campaign_id="camp-vis",
        run_id=f"run-{renderer}-{criterion_tag}",
        attempt_id=1,
        candidate_seq=1,
        call_id="c-vis-1",
        subject_base_digest="a" * 64,
        signer_id="obs-1",
        key_id="k-obs",
        private_key_hex=obs_priv,
        store=store,
    )

    assert res.verdict == CriterionVerdict.PASS, res.reason
    assert res.observation.console_errors == []
    assert res.observation.csp_violations == []
    assert res.observation.controls_verified == ["play", "pause", "reset"]
    assert res.observation.state_progression_verified is True
    assert shot_path.is_file()
    with Image.open(shot_path) as img:
        assert img.size == (viewport_w, viewport_h)

    raw_obs = json.loads(res.observation.model_dump_json())
    sig_hex = raw_obs.pop("signature_hex")
    assert verify_attestation(raw_obs, sig_hex, obs_pub)
    assert res.artifact_ref is not None
