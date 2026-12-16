# Plan Fase 3: Cargador de Plugins, CLI y Plugin `animation`

- **Fecha:** 2026-12-12
- **Estado:** Aprobado y ejecutado

## Alcance Planificado
1. **Núcleo (`src/harness7/` y `scripts/`):**
   - Extender `contracts.py` con `ArtifactKind.VISUAL_OBSERVATION`, `VisualObservation`, `PluginToolDeclaration`, `PluginManifest` y `TaskSpec`, y registrarlos en `scripts/gen_schemas.py` (22 JSON Schema 2020-12).
   - Implementar `src/harness7/plugins.py` (`PluginLoader` con pinning SHA-256 de manifiesto y assets locales, `allowed_data_classes` y aislamiento por `application_id`).
   - Implementar `src/harness7/cli.py` (`run_task_spec` y `main`) ejecutando `AcceptanceService -> HarnessController -> ExecutionSupervisor/Worker -> EvidenceEmitter -> SemanticVerifier -> CampaignAggregator`.
2. **Plugin `plugins/animation/`:**
   - `manifest.json` y `assets/three.min.js` fijado localmente por SHA-256 (sin CDNs externos).
   - `schema.py` (`AnimationBrief`, `SceneSpec` en unidades SI — `AN-01`).
   - `physics.py` (simulador determinista `2.0 m`, `e=0.65`, `g=9.81 m/s²` + oráculo `AN-02`).
   - `renderers/canvas2d.py` y `renderers/threejs.py` con CSP estricta y controles `play`/`pause`/`reset`.
   - `oracles.py`: escáner HTML/CSP (`AN-03`) y oráculo visual real con Playwright Chromium (`AN-04` `1280x720`, `AN-05` `390x844`) usando `--use-gl=angle --use-angle=swiftshader`.
3. **Pruebas:**
   - `tests/visual/test_animation_visual.py` (`AN-01..AN-05` + negativas) y `tests/acceptance/test_phase3_plugins_cli.py` (`PluginLoader`, CLI y `AN-06`).

## Resultado
Plan ejecutado y verificado al 100% en [2026-12-12-fase-3-plugins-cli-animation.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/walkthroughs/2026-12-12-fase-3-plugins-cli-animation.md).
