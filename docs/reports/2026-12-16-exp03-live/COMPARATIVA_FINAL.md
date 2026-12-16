# Comparativa Final — Benchmark A/B/C/D (Arnés 7.1.5)

- **Generado:** `2026-12-16T11:51:53Z`
- **Modelo:** `deepseek/deepseek-chat` | **Modo Arnés 7:** `live`
- **Objetivo común:** Genera un archivo bouncing_ball.html autocontenido usando Three.js offline mediante <script src="./three.min.js"></script> local (prohibido cualquier CDN o URL externa) que simule en unidades SI una pelota cayendo desde height_m=2.0 (altura libre de la base sobre el suelo, reposo en y=0.0), restitution=0.65, gravity=9.81 m/s^2, duration_s=6.0. Incluye CSP estricta (default-src 'none'; script-src 'self' 'sha256-...'; style-src 'unsafe-inline'; img-src data: blob:;), botones táctiles/ratón #play, #pause y #reset funcionales en escritorio (1280x720) y móvil (390x844), cero errores de consola/CSP, trayectoria en `const SAMPLES = [...]` (array de objetos {"t_s": float, "y_m": float, "vy_mps": float} muestreado durante los 6.0 s) y telemetría actualizada en `window.__HARNESS_SCENE_STATE__ = { frameIndex, t_s, playing, height_m, velocity_mps, bounces }`.

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | evaluation_seconds | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `NO_EVIDENCE` | `PASS` | `FAIL` | `FAIL` | 41.147 | 2.675 | LIVE_REMOTE closed-loop (deepseek/deepseek-chat, attempts=3, returns=2, passed=False) |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 300.110 | 0.000 | Timeout tras 300.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT` | `PASS` | `PASS` | `FAIL` | `FAIL` | 300.049 | 7.958 | Timeout tras 300.0s; artefacto evaluado |
