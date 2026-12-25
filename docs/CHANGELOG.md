# Changelog — Arnés 7.1.5

Registro cronológico de cambios, mejoras y correcciones del proyecto.

## [HERMES-DORY-01 / DORY-PILOT-01] - 2026-12-25

### Added
- Plugin desacoplado `plugins/hermes_dory/` sin tocar `src/harness7/`:
  - [ontology.json](plugins/hermes_dory/ontology.json) y [ontology.py](plugins/hermes_dory/ontology.py) (3 criterios `HD-01..HD-03`, 8 categorías disjuntas, 6 eventos `PILOT_*`).
  - [manifest.json](plugins/hermes_dory/manifest.json), [schema.py](plugins/hermes_dory/schema.py), [oracles.py](plugins/hermes_dory/oracles.py), [fixer.py](plugins/hermes_dory/fixer.py), [runner.py](plugins/hermes_dory/runner.py) y [README.md](plugins/hermes_dory/README.md).
- Regresiones ejecutables `evals/regressions/REG-005-hermes-dory-reject-network.json` y `evals/regressions/REG-006-hermes-dory-digest-mismatch.json`, conectadas a [test_regressions_suite.py](tests/contracts/test_regressions_suite.py).
- Script empírico reproducible [run_dory_pilot_empirical.py](scripts/run_dory_pilot_empirical.py) (escenarios `E-HD-1..E-HD-4`, `acceptance_level="advisory_structural"`).
- Suites reales de ontología, manifiesto, esquema, oráculos, fixer y piloto (`test_hermes_dory_*.py`).

## [Benchmark v5 FINAL] - 2026-12-25 — `exp05-live` en CachyOS

### Added
- Informe [BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md](BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md) con la corrida `exp05-live` (commit `00e9c8f`, Arnés 7.1.5 `live`, DeepSeek, 300 s): `arnes7` acredita 4/4 en el primer intento, `mini-swe-agent` mantiene 4/4 en su artefacto y comparativa exp04 → exp05.
- Copias crudas en [reports/2026-12-25-exp05-live/](reports/2026-12-25-exp05-live/): [COMPARATIVA_FINAL.md](reports/2026-12-25-exp05-live/COMPARATIVA_FINAL.md) y [benchmark_report.json](reports/2026-12-25-exp05-live/benchmark_report.json).

## [FrontierPackage, Observabilidad y Vertical E2E CORE] - 2026-12-25

### Added
- Contrato `FrontierBudget`, `FrontierProvenance` y `FrontierPackage` (`schema_version = "1.0.0"`) en [contracts.py](src/harness7/contracts.py), envolviendo `TaskSpec` sin romper `taskspec-1.0.0.schema.json` (23 esquemas en `schemas/`).
- Validador estricto JSON Schema 2020-12 [frontier.py](src/harness7/frontier.py) con límites de bytes/profundidad, JSON estricto, bloqueo de `$ref` externos y rechazo de versiones desconocidas.
- Emisor de observabilidad append-only [telemetry.py](src/harness7/telemetry.py) (`telemetry.jsonl` + `run_summary.json`, `advisory_only=true`) estrictamente fuera del espacio editable (Regla 7).
- Orquestador vertical CORE [vertical_core.py](src/harness7/vertical_core.py) con ciclo `PLAN -> BUILD -> VERIFY (AgentFixer) -> return -> BUILD -> VERIFY (T08 + Ed25519) -> RECOVERY (O-01)`.
- Flags CLI `--frontier-package` y `--telemetry-dir` en [cli.py](src/harness7/cli.py).
- Casos de regresión ejecutables en `evals/regressions/REG-001..REG-004*.json` + suite [test_regressions_suite.py](tests/contracts/test_regressions_suite.py).
- Script [generate_m1_evidence.py](scripts/generate_m1_evidence.py) para evidencia local G2/G4/G5 fuera de `audit/m1/`.
- Suites [test_frontier_package.py](tests/contracts/test_frontier_package.py), [test_telemetry.py](tests/unit/test_telemetry.py) y [test_vertical_core_e2e.py](tests/integration/test_vertical_core_e2e.py).

### Changed
- Actualizado [ANTIGRAVITY_HANDOFF.md](ANTIGRAVITY_HANDOFF.md) al estado real (23 esquemas, comandos offline Windows, `--frontier-package` y scripts M1).

## [Pre-R0 y Paquete de Auditoría M1 (v1.8)] - 2026-12-23

### Changed (Fase A — Limpieza de Núcleo Agnóstico Pre-R0)
- **PRE-01:** Desacoplado [live_agent.py](src/harness7/live_agent.py) de `plugins.animation`; movido `LiveAnimationRunner` y `evaluate_html_samples_an02` a [plugins/animation/live_runner.py](plugins/animation/live_runner.py) y actualizados los consumidores (`evals/benchmarks/orchestrate_ab_suite.py`, `tests/integration/test_live_closed_loop.py`).
- **PRE-02:** Desacoplado [agentfixer.py](src/harness7/agentfixer.py) de la taxonomía de cómic; movidos `ComicFailureCategory`/`FailureCategory`, `COMIC_FAILURE_CATALOG` y `diagnose_comic_failures` a [plugins/comic/fixer.py](plugins/comic/fixer.py).
- **PRE-03:** Generalizado `VisualObservation.renderer` en [contracts.py](src/harness7/contracts.py) a `str` no vacío con patrón seguro (`^[a-z0-9][a-z0-9._-]{0,63}$`), regenerados los 22 esquemas en `schemas/` y documentada la retrocompatibilidad en [ADR-001-visual-observation-renderer-generico.md](adr/ADR-001-visual-observation-renderer-generico.md).
- **PRE-04:** Propagado `skip_direct_api: bool` desde `--runtime antigravity` en [cli.py](src/harness7/cli.py) hasta `run_task_spec` y `LiveAnimationRunner`, con prueba real de regresión (`0` peticiones HTTP salientes).
- **PRE-05:** Configurado `norecursedirs` en [pyproject.toml](pyproject.toml) excluyendo `evals/ab_runs`, `evals/audit_runs` y `.playwright-browsers`.
- Añadida guardia arquitectónica AST [test_core_is_domain_agnostic.py](tests/architecture/test_core_is_domain_agnostic.py).

### Added (Fase B — Paquete de Auditoría Independiente M1 y Suite G4)
- Especificación consolidada [SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md](SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md).
- Paquete completo `audit/m1/` (`README.md`, `REVIEW_RULES.md`, `templates/G1_template.json..G5_template.json`, `checklists/R0_R9_checklist.{json,csv}`, `examples/{defect,correction,regression}_example.json` con `"synthetic_example": true`, y `SHA256SUMS.json` en estado `NOT_EVALUATED`/`INSUFFICIENT`).
- Herramienta determinista [scripts/audit_m1_tools.py](scripts/audit_m1_tools.py) (`checksums [--verify]` y `freeze-r0` escribiendo fuera de `audit/m1/` en `evals/audit_runs/<timestamp>/`).
- Suite adversarial real G4 [test_g4_adversarial_boundaries.py](tests/security/test_g4_adversarial_boundaries.py) y verificación de integridad del paquete M1 [test_audit_m1_package.py](tests/contracts/test_audit_m1_package.py).

## [Fase 5 — Antigravity Host, AgentFixer y Plugin `comic`] - 2026-12-16

### Added
- Detector de entorno [runtime_env.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/runtime_env.py) (`ANTIGRAVITY_HOST` vs `STANDALONE_API`) y flag `--runtime auto|antigravity|api` en [cli.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/cli.py) para ejecutar el arnés completo dentro de Antigravity omitiendo llamadas API externas (`skip_direct_api=True`).
- Módulo [agentfixer.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/agentfixer.py) inspirado en `arXiv:2603.29848v1` (detección → causa raíz → *fix recommendations* `advisory_only`) integrado con `LearningRegistry` (`L-01`).
- Plugin `plugins/comic/` ([manifest.json](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/comic/manifest.json), [schema.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/comic/schema.py), [oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/comic/oracles.py)) con oráculos deterministas `CM-01`, `CM-02` y `CM-03`.
- Suite de aceptación [test_antigravity_comic_agentfixer.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/acceptance/test_antigravity_comic_agentfixer.py).

## [Benchmark v4 FINAL] - 2026-12-16 — `exp04-live` en CachyOS

### Added
- Informe [BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md](BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md) con la corrida final `exp04-live` (commit `f3e3fce`, Arnés 7.1.5 `live`, DeepSeek, 300 s): tabla final, 3/4 de `arnes7`, 4/4 de `mini-swe-agent` y comparativa exp03 → exp04.
- Copias crudas en [reports/2026-12-16-exp04-live/](reports/2026-12-16-exp04-live/): [COMPARATIVA_FINAL.md](reports/2026-12-16-exp04-live/COMPARATIVA_FINAL.md) y [benchmark_report.json](reports/2026-12-16-exp04-live/benchmark_report.json).

## [Benchmark v3 LIVE_LOOP] - 2026-12-16 — Bucle cerrado `LIVE_REMOTE` en CachyOS

### Added
- Informe [BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md) con la corrida `exp03-live` (commit `6d7a652`, Arnés 7.1.5 `live`, DeepSeek, 300 s): tabla oficial, intentos/retornos de `LiveAnimationRunner`, resultado de `seal_html_csp` y netns, y comparativa exp02 vs exp03.
- Copias crudas en [reports/2026-12-16-exp03-live/](reports/2026-12-16-exp03-live/): [COMPARATIVA_FINAL.md](reports/2026-12-16-exp03-live/COMPARATIVA_FINAL.md) y [benchmark_report.json](reports/2026-12-16-exp03-live/benchmark_report.json).

## [Fase 4] - 2026-12-16 — Bucle Cerrado `LIVE_REMOTE` y Sellado Determinista de CSP

### Added
- `seal_html_csp` en [oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py) para sellar deterministamente hashes SHA-256 de CSP sobre scripts inline.
- Ejecutor de bucle cerrado `LiveAnimationRunner` (`PLAN -> BUILD -> VERIFY -> return -> BUILD`) en [live_agent.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/live_agent.py), conectado a `--arnes7-mode live` en [orchestrate_ab_suite.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/evals/benchmarks/orchestrate_ab_suite.py).
- Prueba de integración real sin mocks [test_live_closed_loop.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/integration/test_live_closed_loop.py) acreditando recuperación guiada por oráculos y `CampaignReport` con `core = ACCEPTED` y `live = ACCEPTED`.

## [Benchmark v2 LIVE] - 2026-12-16 — Arnés 7.1.5 live + DeepSeek en CachyOS

### Added
- Informe [BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md) con la corrida v2 (Arnés 7.1.5 en modo `live`, DeepSeek, 300 s), tabla oficial, diagnóstico por brazo y límites de aislamiento.
- Copias crudas en [reports/2026-12-16-exp02-live/](reports/2026-12-16-exp02-live/): [COMPARATIVA_FINAL.md](reports/2026-12-16-exp02-live/COMPARATIVA_FINAL.md) y [benchmark_report.json](reports/2026-12-16-exp02-live/benchmark_report.json).

## [Benchmark] - 2026-12-16 — Resultados A/B/C/D en CachyOS con DeepSeek

### Fixed
- **Benchmark v2 y `LIVE_REMOTE`:** corregido el falso positivo de comentarios JS `//` y permitido `./three.min.js` local verificado por SHA-256 en `AN-03` ([oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py)); aislados los workspaces en `/tmp` fuera del repositorio, actualizadas las plantillas CLI de `freehand` y `mini-swe-agent`, añadido `TIMEOUT_PARTIAL`, `--model`, `--strict-exit` y cliente `LIVE_REMOTE` stdlib ([llm_remote.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/adapters/llm_remote.py)). Ver [2026-12-16-benchmark-v2-aislamiento-y-an03.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/fixes/2026-12-16-benchmark-v2-aislamiento-y-an03.md).

### Added
- Informe [BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md) con la ejecución del benchmark comparativo A/B/C/D (DeepSeek, CachyOS, 240 s), las tablas oficial y post-hoc, tasas de éxito, hallazgos de seguridad/física y el diagnóstico de los defectos abiertos del orquestador y de los oráculos. No se modificó código de producción en esta entrega.

## [Fase 3] - 2026-12-12 — Cargador de Plugins, CLI y Plugin `animation`

### Added
- Contratos `VisualObservation`, `PluginToolDeclaration`, `PluginManifest` y `TaskSpec` en [contracts.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/contracts.py) y 22 esquemas JSON Schema 2020-12 vía [gen_schemas.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/scripts/gen_schemas.py).
- Cargador seguro de plugins [plugins.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/plugins.py) con verificación SHA-256 de manifiesto y assets, `allowed_data_classes` y aislamiento por `application_id`.
- CLI ejecutable [cli.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/cli.py) para ejecutar `TaskSpec` de extremo a extremo sobre `files-json`, `sqlite-row` y `animation`.
- Plugin `plugins/animation/`: [manifest.json](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/manifest.json), [schema.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/schema.py), [physics.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/physics.py), bundle local verificado `assets/three.min.js` + `MANIFEST.sha256`, renderers [canvas2d.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/renderers/canvas2d.py) y [threejs.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/renderers/threejs.py) con CSP estricta, y [oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py) (escáner HTML/CSP `AN-03` y verificación visual Playwright `AN-04`/`AN-05` con `--use-gl=angle --use-angle=swiftshader`).
- Suites reales [test_animation_visual.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/visual/test_animation_visual.py) y [test_phase3_plugins_cli.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/acceptance/test_phase3_plugins_cli.py).
- Suite de benchmark comparativo A/B/C/D en [orchestrate_ab_suite.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/evals/benchmarks/orchestrate_ab_suite.py), integración real en [test_benchmark_orchestrator.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/integration/test_benchmark_orchestrator.py) y guía [BENCHMARK_CACHYOS.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/BENCHMARK_CACHYOS.md).

## [Fase 2] - 2026-12-12 — Cierre completo de CORE (`files-json` y `sqlite-row`)

### Added
- Especificación formal del núcleo en [SPEC_ARNES_7_1_5.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/SPEC_ARNES_7_1_5.md).
- Nuevos `ArtifactKind` y modelos Pydantic v2 estrictos (`AuditLogSnapshot`, `RuntimeSnapshot`, `ReconciliationRecord`, `RegressionRecord`) en [contracts.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/contracts.py), ampliando [gen_schemas.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/scripts/gen_schemas.py) a 19 JSON Schema 2020-12.
- Adaptadores reales y observadores independientes Ed25519: [files.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/adapters/files.py) (`file-bytes/1`) y [sqlite.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/adapters/sqlite.py) (`sqlite-row/1`).
- Herramientas SQLite restringidas (`sqlite.read_projection`, `sqlite.mutate_rows`) en [worker.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/worker.py) con bloqueo de `ATTACH`/`PRAGMA`/DDL/multi-statement y escrituras fuera de `BUILD`.
- Emisor de evidencia sin autoridad de decisión en [evidence.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/evidence.py).
- Aprendizaje gobernado (`LearningRegistry`, casos en `evals/regressions/` y `error_memory.json` estrictamente `advisory_only`) en [learning.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/learning.py).
- 14 oráculos deterministas CORE (`G-01`, `G-03`, `G-04`, `G-04b`, `G-05`, `G-06a`, `O-01`, `O-02`, `E2E-01`, `R-01`, `R-02`, `R-03`, `S-01`, `L-01`) en [core_oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/oracles/core_oracles.py), integrados en [verifier.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/verifier.py).
- Suites reales sin mocks: [test_core_e2e_integration.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/integration/test_core_e2e_integration.py) y [test_sandbox_security.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/security/test_sandbox_security.py) (36 tests en verde).

### Changed
- Validación de `db_path` anti-escape y whitelist para `DATABASE` en [policy.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/policy.py).
- Exportadores firmados `export_audit_snapshot`, `export_runtime_snapshot` y `export_reconciliation_record` en [controller.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/controller.py).

## [Fase 1] - 2026-12-12 — Estructura inicial y módulos base

### Added
- Estructura de repositorio generada con `script_de_empaquetado_e_inicializaci_n.py`, [pyproject.toml](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/pyproject.toml) y [AGENTS.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/AGENTS.md).
- Reubicación de los módulos principales (`aggregator.py`, `controller.py`, `policy.py`, `promotion.py`, `recovery.py`, `supervisor.py`, `verifier.py`, `worker.py`) y suites de aceptación/contrato.
- Implementación de módulos base: [crypto.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/crypto.py), [contracts.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/contracts.py), [file_bytes.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/canonical/file_bytes.py), [sqlite_row.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/canonical/sqlite_row.py), [store.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/store.py), [acceptance.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/acceptance.py), [g02.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/oracles/g02.py) y [gen_schemas.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/scripts/gen_schemas.py).

### Fixed
- Compatibilidad multiplataforma Windows/Linux para `resource.setrlimit`, `os.killpg` y `os.fsync` de directorios en `worker.py`, `supervisor.py` y `promotion.py`.
- Ajustes de tipado estricto y configuración `pythonpath` en `pyproject.toml` (26 tests en verde).
