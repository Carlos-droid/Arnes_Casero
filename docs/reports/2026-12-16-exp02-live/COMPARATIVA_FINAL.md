# Comparativa Final — Benchmark A/B/C/D (Arnés 7.1.5)

- **Generado:** `2026-12-16T10:19:35Z`
- **Modelo:** `deepseek/deepseek-chat` | **Modo Arnés 7:** `live`
- **Objetivo común:** Genera un archivo bouncing_ball.html autocontenido usando Three.js offline (mediante <script src="./three.min.js"></script> local con script-src 'self' o incrustado inline con su hash SHA-256 en CSP; prohibido cualquier CDN o URL externa) que simule en unidades SI una pelota cayendo desde height_m=2.0, restitution=0.65, gravity=9.81 m/s^2, duration_s=6.0. Incluye CSP estricta (default-src 'none'; script-src 'self' 'sha256-...'; style-src 'unsafe-inline'; img-src data: blob:;), controles táctiles/ratón #btn-play, #btn-pause y #btn-reset funcionales en escritorio (1280x720) y móvil (390x844), cero errores de consola/CSP, trayectoria en `const SAMPLES = [{"t": float, "y": float, "vy": float, "rest": bool}, ...];` y telemetría actualizada en window.__HARNESS_SCENE_STATE__ con las claves exactas: {"frameIndex": int, "t_s": float, "y_m": float, "vy_m_s": float, "playing": bool, "at_rest": bool}.

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | Gen (s) | Eval (s) | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `NO_EVIDENCE` | `FAIL` | `FAIL` | `FAIL` | 8.806 | 3.847 | LIVE_REMOTE (deepseek-flash) via harness7.cli |
| `freehand` | `TIMEOUT_PARTIAL` | `PASS` | `PASS` | `PASS` | `PASS` | 300.053 | 10.645 | Timeout tras 300.0s; artefacto parcial evaluado |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_PARTIAL` | `FAIL` | `PASS` | `PASS` | `PASS` | 300.059 | 3.585 | Timeout tras 300.0s; artefacto parcial evaluado |
