from __future__ import annotations

import html
import json
from pathlib import Path

from harness7.crypto import sha256_hex
from plugins.animation.physics import PhysicsSimulationResult, simulate_bouncing_ball
from plugins.animation.renderers.canvas2d import RenderedHtmlArtifact, csp_sha256_token
from plugins.animation.schema import SceneSpec

THREE_JS_ASSET_PATH = Path(__file__).resolve().parent.parent / "assets" / "three.min.js"
THREE_JS_PINNED_SHA256 = (
    "f34446bf875b5fb0dcd93819ffe1d9e182d46634ee855f5d904c6c4ac7cdbc95"
)


class ThreeAssetError(RuntimeError):
    """Error de integridad en el bundle local de Three.js."""


def load_verified_three_js(asset_path: Path | None = None) -> str:
    """Carga el bundle local de Three.js verificando su SHA-256 fijado."""
    path = asset_path or THREE_JS_ASSET_PATH
    if not path.is_file():
        raise ThreeAssetError(f"Asset local Three.js no encontrado: {path}")
    raw_bytes = path.read_bytes()
    actual_sha = sha256_hex(raw_bytes)
    if actual_sha != THREE_JS_PINNED_SHA256:
        raise ThreeAssetError(
            f"SHA-256 de three.min.js inválido: esperado {THREE_JS_PINNED_SHA256}, "
            f"obtenido {actual_sha}"
        )
    text = raw_bytes.decode("utf-8")
    if "</script>" in text.lower():
        raise ThreeAssetError("three.min.js contiene cierre </script> no permitido")
    return text


def render_threejs_html(
    scene: SceneSpec,
    sim: PhysicsSimulationResult | None = None,
    *,
    three_asset_path: Path | None = None,
) -> RenderedHtmlArtifact:
    """Genera HTML autocontenido con Three.js local sin CDN y CSP estricta."""
    three_src = load_verified_three_js(three_asset_path)
    sim_res = sim or simulate_bouncing_ball(scene)

    samples_json = json.dumps(
        [
            {"t": s.t_s, "y": s.y_m, "vy": s.vy_m_s, "rest": s.at_rest}
            for s in sim_res.samples
        ],
        separators=(",", ":"),
    )
    scene_cfg = json.dumps(
        {
            "radius_m": scene.geometry.radius_m,
            "color": scene.material.color_hex,
            "roughness": scene.material.roughness,
            "metalness": scene.material.metalness,
            "cam_pos": list(scene.camera.position_m),
            "cam_target": list(scene.camera.target_m),
            "fov": scene.camera.fov_deg,
            "ambient": scene.lights.ambient_intensity,
            "dir_intensity": scene.lights.directional_intensity,
            "dir_pos": list(scene.lights.directional_position_m),
            "dt_s": scene.brief.dt_s,
        },
        separators=(",", ":"),
    )

    app_script = f"""
(function() {{
  "use strict";
  const SAMPLES = {samples_json};
  const CFG = {scene_cfg};
  const container = document.getElementById("viewport");
  const statusEl = document.getElementById("telemetry-text");
  const btnPlay = document.getElementById("btn-play");
  const btnPause = document.getElementById("btn-pause");
  const btnReset = document.getElementById("btn-reset");

  window.__HARNESS_CSP_VIOLATIONS__ = [];
  document.addEventListener("securitypolicyviolation", function(ev) {{
    window.__HARNESS_CSP_VIOLATIONS__.push(ev.violatedDirective + ":" + ev.blockedURI);
  }});

  const w = Math.max(300, container.clientWidth || 640);
  const h = Math.max(240, container.clientHeight || 400);

  const threeScene = new THREE.Scene();
  threeScene.background = new THREE.Color(0x0f172a);

  const camera = new THREE.PerspectiveCamera(CFG.fov, w / h, 0.1, 100);
  camera.position.set(CFG.cam_pos[0], CFG.cam_pos[1], CFG.cam_pos[2]);
  camera.lookAt(CFG.cam_target[0], CFG.cam_target[1], CFG.cam_target[2]);

  const renderer = new THREE.WebGLRenderer({{
    antialias: true, preserveDrawingBuffer: true
  }});
  renderer.setSize(w, h);
  container.appendChild(renderer.domElement);

  const ambient = new THREE.AmbientLight(0xffffff, CFG.ambient);
  threeScene.add(ambient);
  const dirLight = new THREE.DirectionalLight(0xffffff, CFG.dir_intensity);
  dirLight.position.set(CFG.dir_pos[0], CFG.dir_pos[1], CFG.dir_pos[2]);
  threeScene.add(dirLight);

  const floorGeo = new THREE.PlaneGeometry(8, 8);
  const floorMat = new THREE.MeshStandardMaterial({{
    color: 0x334155, roughness: 0.8
  }});
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.rotation.x = -Math.PI / 2;
  threeScene.add(floor);

  const ballGeo = new THREE.SphereGeometry(CFG.radius_m, 32, 32);
  const ballMat = new THREE.MeshStandardMaterial({{
    color: CFG.color,
    roughness: CFG.roughness,
    metalness: CFG.metalness
  }});
  const ball = new THREE.Mesh(ballGeo, ballMat);
  threeScene.add(ball);

  let idx = 0;
  let playing = false;
  let rafId = null;
  let lastTs = null;
  let acc = 0;

  function syncAndRender() {{
    const s = SAMPLES[idx] || SAMPLES[SAMPLES.length - 1];
    ball.position.set(0, CFG.radius_m + s.y, 0);
    renderer.render(threeScene, camera);
    window.__HARNESS_SCENE_STATE__ = {{
      renderer: "threejs",
      threeVersion: THREE.REVISION,
      playing: playing,
      frameIndex: idx,
      totalFrames: SAMPLES.length,
      t_s: s.t,
      y_m: s.y,
      vy_m_s: s.vy,
      at_rest: s.rest
    }};
    statusEl.textContent = (
      "Three r" + THREE.REVISION + " t=" + s.t.toFixed(2) +
      "s y=" + s.y.toFixed(2) + "m"
    );
  }}

  function tick(ts) {{
    if (!playing) return;
    if (lastTs === null) lastTs = ts;
    const elapsed = (ts - lastTs) / 1000.0;
    lastTs = ts;
    acc += Math.min(elapsed, 0.05);
    while (acc >= CFG.dt_s && idx < SAMPLES.length - 1) {{
      idx += 1;
      acc -= CFG.dt_s;
    }}
    syncAndRender();
    if (idx < SAMPLES.length - 1) {{
      rafId = window.requestAnimationFrame(tick);
    }} else {{
      playing = false;
      syncAndRender();
    }}
  }}

  btnPlay.addEventListener("click", function() {{
    if (idx >= SAMPLES.length - 1) idx = 0;
    playing = true;
    lastTs = null;
    syncAndRender();
    rafId = window.requestAnimationFrame(tick);
  }});

  btnPause.addEventListener("click", function() {{
    playing = false;
    if (rafId !== null) window.cancelAnimationFrame(rafId);
    rafId = null;
    syncAndRender();
  }});

  btnReset.addEventListener("click", function() {{
    playing = false;
    if (rafId !== null) window.cancelAnimationFrame(rafId);
    rafId = null;
    idx = 0;
    acc = 0;
    lastTs = null;
    syncAndRender();
  }});

  syncAndRender();
}})();
"""
    three_hash = csp_sha256_token(three_src)
    app_hash = csp_sha256_token(app_script)
    csp = (
        f"default-src 'none'; script-src 'self' {three_hash} {app_hash}; "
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
        "#viewport{width:100%;max-width:960px;height:60vh;border:1px solid #334155;"
        "border-radius:8px;overflow:hidden;}\n"
        ".controls{display:flex;gap:10px;margin-top:12px;}\n"
        "button{padding:10px 18px;border:none;border-radius:6px;background:#2563eb;"
        "color:#fff;font-size:15px;cursor:pointer;touch-action:manipulation;}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{safe_title}</h1>\n"
        '<div id="viewport"></div>\n'
        '<div class="controls">\n'
        '<button id="btn-play" type="button">Play</button>\n'
        '<button id="btn-pause" type="button">Pause</button>\n'
        '<button id="btn-reset" type="button">Reset</button>\n'
        "</div>\n"
        '<p id="telemetry-text"></p>\n'
        f"<script>{three_src}</script>\n"
        f"<script>{app_script}</script>\n"
        "</body>\n"
        "</html>\n"
    )
    return RenderedHtmlArtifact(
        html=doc,
        csp_header=csp,
        script_hashes=(three_hash, app_hash),
        renderer="threejs",
    )
