# Comparativa Final — Benchmark A/B/C/D (Arnés 7.1.5)

- **Generado:** `2026-12-16T12:52:44Z`
- **Modelo:** `deepseek/deepseek-chat` | **Modo Arnés 7:** `live`
- **Objetivo común:** Genera un archivo bouncing_ball.html autocontenido usando Three.js offline mediante <script src="./three.min.js"></script> local (prohibido cualquier CDN o URL externa) que simule en unidades SI una pelota cayendo desde height_m=2.0 (altura libre de la base sobre el suelo, reposo en y=0.0), restitution=0.65, gravity=9.81 m/s^2, duration_s=6.0. Incluye CSP estricta dentro de <head> (default-src 'none'; script-src 'self' 'sha256-...'; style-src 'unsafe-inline'; img-src data: blob:;), botones táctiles/ratón #play, #pause y #reset funcionales en escritorio (1280x720) y móvil (390x844) donde #reset reinicia a frameIndex=0, t_s=0 y playing=false (en pausa), cero errores de consola/CSP, trayectoria en `const SAMPLES = [...]` (calculada en bucle JS o literal y expuesta en `window.__HARNESS_SAMPLES__` con objetos {"t_s": float, "y_m": float, "vy_mps": float} durante 6.0 s) y telemetría actualizada en `window.__HARNESS_SCENE_STATE__ = { frameIndex, t_s, playing, height_m, velocity_mps, bounces }`.

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | evaluation_seconds | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `FAIL` | `PASS` | `PASS` | `PASS` | 42.664 | 4.137 | LIVE_REMOTE closed-loop (deepseek/deepseek-chat, attempts=3, returns=2, passed=False) |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 300.094 | 0.000 | Timeout tras 300.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT` | `PASS` | `PASS` | `PASS` | `PASS` | 300.073 | 2.990 | Timeout tras 300.0s; artefacto evaluado |
