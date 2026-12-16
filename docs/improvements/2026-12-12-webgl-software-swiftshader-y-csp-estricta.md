# Mejora: WebGL por Software (SwiftShader) y Bundle Offline Three.js con CSP Estricta

- **Fecha:** 2026-12-12
- **Estado:** Verificada
- **Ámbito:** `plugins/animation/renderers/threejs.py`, `plugins/animation/oracles.py`, `plugins/animation/assets/`

## Contexto y Motivación
La verificación visual 3D en entornos headless/CI sin GPU acelerada suele fallar al inicializar contextos WebGL, y cargar Three.js desde un CDN externo rompe el aislamiento sin red y la reproducibilidad criptográfica.

## Cambio Aplicado
1. Se empaquetó localmente `plugins/animation/assets/three.min.js` fijado por SHA-256 en `MANIFEST.sha256` y `manifest.json`, incrustándolo con hash `'sha256-...'` en la cabecera `Content-Security-Policy` (`default-src 'none'`).
2. Se configuró el lanzamiento de Playwright Chromium headless en [oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py) con los flags `--use-gl=angle --use-angle=swiftshader` para habilitar WebGL determinista por software tanto en escritorio (`1280x720`) como en móvil (`390x844`).

## Validación
- `tests/visual/test_animation_visual.py`: 4/4 pruebas reales de Playwright (Canvas 2D y Three.js en `1280x720` y `390x844`) en verde con 0 errores de consola y 0 violaciones CSP.
- `uv run ruff check`, `black --check`, `mypy --strict` y `pytest -q` (**45 passed**).
