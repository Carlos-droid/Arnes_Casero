# Walkthrough — Fase 3: Cargador de Plugins, CLI y Plugin `animation`

- **Fecha:** 2026-12-12
- **Estado:** Completada y verificada

## Cambios Realizados
1. **Núcleo (Contratos, Esquemas, PluginLoader y CLI):**
   - [contracts.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/contracts.py): añadidos `ArtifactKind.VISUAL_OBSERVATION`, `VisualObservation`, `PluginToolDeclaration`, `PluginManifest` y `TaskSpec`.
   - [gen_schemas.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/scripts/gen_schemas.py): **22 esquemas JSON Schema 2020-12** materializados en `schemas/`.
   - [plugins.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/plugins.py): `PluginLoader` con verificación SHA-256 de manifiesto y assets locales, `allowed_data_classes` y aislamiento por `application_id`.
   - [cli.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/cli.py): `run_task_spec` y `main` ejecutando el flujo completo `AcceptanceService -> HarnessController -> ExecutionSupervisor/Worker -> EvidenceEmitter -> SemanticVerifier -> CampaignAggregator`.
2. **Plugin `plugins/animation/`:**
   - [manifest.json](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/manifest.json) y [MANIFEST.sha256](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/assets/MANIFEST.sha256) fijando `assets/three.min.js` (`f34446bf875b5fb0dcd93819ffe1d9e182d46634ee855f5d904c6c4ac7cdbc95`).
   - [schema.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/schema.py): `AnimationBrief` y `SceneSpec` estrictos en unidades SI (`AN-01`).
   - [physics.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/physics.py): simulador físico determinista (`2.0 m`, `e=0.65`, `g=9.81 m/s²`) y oráculo `evaluate_an02` (`AN-02`).
   - [canvas2d.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/renderers/canvas2d.py) y [threejs.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/renderers/threejs.py): HTML autocontenido offline con CSP estricta (`default-src 'none'; script-src 'self' 'sha256-...'; style-src 'unsafe-inline'; img-src data: blob:;`), controles `play`/`pause`/`reset` y telemetría `window.__HARNESS_SCENE_STATE__`.
   - [oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py): escáner HTML/CSP (`AN-03`) y oráculo visual real Playwright (`AN-04` `1280x720`, `AN-05` `390x844`) con `--use-gl=angle --use-angle=swiftshader`, capturas PNG y `VisualObservation` firmada con Ed25519.
3. **Pruebas reales:**
   - [test_animation_visual.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/visual/test_animation_visual.py) (`AN-01..AN-05` + negativas).
   - [test_phase3_plugins_cli.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/acceptance/test_phase3_plugins_cli.py) (`PluginLoader`, CLI y `AN-06` ejecución cruzada entre `files-json`, `sqlite-row` y `animation`).

## Validación (Puerta de Salida Fase 3)
- `uv sync --extra dev --extra visual` + `uv run playwright install chromium`: instalados correctamente.
- `uv run python scripts/gen_schemas.py`: 22 esquemas generados en `schemas/`.
- `uv run ruff check src plugins tests scripts`: `All checks passed!`
- `uv run black --check --line-length 88 src plugins tests scripts`: `43 files would be left unchanged.`
- `uv run mypy --strict src plugins tests scripts`: `Success: no issues found in 43 source files`
- `uv run pytest -q`: **`45 passed in 24.98s`**
