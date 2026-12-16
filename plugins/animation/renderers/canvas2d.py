from __future__ import annotations

import base64
import hashlib
import html
import json
from dataclasses import dataclass

from plugins.animation.physics import PhysicsSimulationResult, simulate_bouncing_ball
from plugins.animation.schema import SceneSpec


@dataclass(frozen=True)
class RenderedHtmlArtifact:
    html: str
    csp_header: str
    script_hashes: tuple[str, ...]
    renderer: str


def csp_sha256_token(script_body: str) -> str:
    digest = hashlib.sha256(script_body.encode("utf-8")).digest()
    b64 = base64.b64encode(digest).decode("ascii")
    return f"'sha256-{b64}'"


def render_canvas2d_html(
    scene: SceneSpec,
    sim: PhysicsSimulationResult | None = None,
) -> RenderedHtmlArtifact:
    """Genera HTML autocontenido Canvas 2D con CSP estricta y controles táctiles."""
    sim_res = sim or simulate_bouncing_ball(scene)
    samples_json = json.dumps(
        [
            {"t": s.t_s, "y": s.y_m, "vy": s.vy_m_s, "rest": s.at_rest}
            for s in sim_res.samples
        ],
        separators=(",", ":"),
    )
    meta_json = json.dumps(
        {
            "height_m": scene.brief.height_m,
            "radius_m": scene.geometry.radius_m,
            "color": scene.material.color_hex,
            "duration_s": scene.brief.duration_s,
            "dt_s": scene.brief.dt_s,
            "renderer": "canvas2d",
        },
        separators=(",", ":"),
    )

    script_body = f"""
(function() {{
  "use strict";
  const SAMPLES = {samples_json};
  const META = {meta_json};
  const canvas = document.getElementById("scene-canvas");
  const ctx = canvas.getContext("2d");
  const statusEl = document.getElementById("telemetry-text");
  const btnPlay = document.getElementById("btn-play");
  const btnPause = document.getElementById("btn-pause");
  const btnReset = document.getElementById("btn-reset");

  let idx = 0;
  let playing = false;
  let rafId = null;
  let lastTs = null;
  let acc = 0;

  window.__HARNESS_CSP_VIOLATIONS__ = [];
  document.addEventListener("securitypolicyviolation", function(ev) {{
    window.__HARNESS_CSP_VIOLATIONS__.push(ev.violatedDirective + ":" + ev.blockedURI);
  }});

  function syncState() {{
    const s = SAMPLES[idx] || SAMPLES[SAMPLES.length - 1];
    window.__HARNESS_SCENE_STATE__ = {{
      renderer: "canvas2d",
      playing: playing,
      frameIndex: idx,
      totalFrames: SAMPLES.length,
      t_s: s.t,
      y_m: s.y,
      vy_m_s: s.vy,
      at_rest: s.rest
    }};
    statusEl.textContent = "t=" + s.t.toFixed(2) + "s y=" + s.y.toFixed(2) + "m";
  }}

  function draw() {{
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(300, Math.floor(rect.width));
    const h = Math.max(240, Math.floor(rect.height));
    if (canvas.width !== w || canvas.height !== h) {{
      canvas.width = w;
      canvas.height = h;
    }}
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, w, h);

    const floorY = h - 40;
    ctx.strokeStyle = "#94a3b8";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(20, floorY);
    ctx.lineTo(w - 20, floorY);
    ctx.stroke();

    const s = SAMPLES[idx] || SAMPLES[SAMPLES.length - 1];
    const maxH = Math.max(META.height_m + META.radius_m * 2, 1.0);
    const pxPerM = (floorY - 40) / maxH;
    const rPx = Math.max(10, META.radius_m * pxPerM);
    const cy = floorY - rPx - s.y * pxPerM;

    ctx.fillStyle = META.color;
    ctx.beginPath();
    ctx.arc(w / 2, cy, rPx, 0, Math.PI * 2);
    ctx.fill();
    syncState();
  }}

  function tick(ts) {{
    if (!playing) return;
    if (lastTs === null) lastTs = ts;
    const elapsed = (ts - lastTs) / 1000.0;
    lastTs = ts;
    acc += Math.min(elapsed, 0.05);
    while (acc >= META.dt_s && idx < SAMPLES.length - 1) {{
      idx += 1;
      acc -= META.dt_s;
    }}
    draw();
    if (idx < SAMPLES.length - 1) {{
      rafId = window.requestAnimationFrame(tick);
    }} else {{
      playing = false;
      syncState();
    }}
  }}

  btnPlay.addEventListener("click", function() {{
    if (idx >= SAMPLES.length - 1) idx = 0;
    playing = true;
    lastTs = null;
    syncState();
    rafId = window.requestAnimationFrame(tick);
  }});

  btnPause.addEventListener("click", function() {{
    playing = false;
    if (rafId !== null) window.cancelAnimationFrame(rafId);
    rafId = null;
    syncState();
  }});

  btnReset.addEventListener("click", function() {{
    playing = false;
    if (rafId !== null) window.cancelAnimationFrame(rafId);
    rafId = null;
    idx = 0;
    acc = 0;
    lastTs = null;
    draw();
  }});

  draw();
}})();
"""
    hash_token = csp_sha256_token(script_body)
    csp = (
        f"default-src 'none'; script-src 'self' {hash_token}; "
        "style-src 'unsafe-inline'; img-src data: blob:;"
    )
    safe_title = html.escape(scene.brief.title)
    doc = (
        "<!DOCTYPE html>\n"
        '<html lang="es">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
        f"<title>{safe_title}</title>\n"
        "<style>\n"
        "body{margin:0;background:#020617;color:#e2e8f0;font-family:sans-serif;"
        "display:flex;flex-direction:column;align-items:center;padding:12px;}\n"
        "#scene-canvas{width:100%;max-width:960px;height:60vh;border:1px solid #334155;"
        "border-radius:8px;}\n"
        ".controls{display:flex;gap:10px;margin-top:12px;}\n"
        "button{padding:10px 18px;border:none;border-radius:6px;background:#2563eb;"
        "color:#fff;font-size:15px;cursor:pointer;touch-action:manipulation;}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{safe_title}</h1>\n"
        '<canvas id="scene-canvas"></canvas>\n'
        '<div class="controls">\n'
        '<button id="btn-play" type="button">Play</button>\n'
        '<button id="btn-pause" type="button">Pause</button>\n'
        '<button id="btn-reset" type="button">Reset</button>\n'
        "</div>\n"
        '<p id="telemetry-text"></p>\n'
        f"<script>{script_body}</script>\n"
        "</body>\n"
        "</html>\n"
    )
    return RenderedHtmlArtifact(
        html=doc,
        csp_header=csp,
        script_hashes=(hash_token,),
        renderer="canvas2d",
    )
