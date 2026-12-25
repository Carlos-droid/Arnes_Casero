# Repositorio de Documentación — Arnés 7.1.5

Centro de documentación versionado del proyecto para registrar cambios, mejoras, correcciones, planes técnicos y walkthroughs verificados.

## Estado Actual del Proyecto
- **Fase 1 (Estructura y núcleo base):** Completada (15 esquemas, 26 tests).
- **Fase 2 (Cierre completo CORE `files-json` y `sqlite-row`):** Completada (19 esquemas, 15 oráculos CORE, 36 tests, `CampaignReport` `CORE=ACCEPTED` / `LIVE=INSUFFICIENT`).
- **Fase 3 (Cargador de plugins, CLI y plugin `animation`):** Completada (22 esquemas, 43 archivos tipados en `mypy --strict`, 45 tests en verde incluyendo Playwright Chromium desktop `1280x720` y móvil `390x844` con WebGL por software).
- **Fase 4 (Bucle cerrado `LIVE_REMOTE` y sellado determinista CSP):** Completada (`LiveAnimationRunner` con `PLAN -> BUILD -> VERIFY -> return -> BUILD`, `seal_html_csp`, `CampaignReport` con `CORE=ACCEPTED` y `LIVE=ACCEPTED`, **50 tests en verde** en 50 archivos bajo `mypy --strict`). Ver [2026-12-16-fase-4-live-closed-loop.md](walkthroughs/2026-12-16-fase-4-live-closed-loop.md).
- **Benchmark comparativo A/B/C/D (2026-12-16):** ejecutado en CachyOS con DeepSeek; resultados, tasas de éxito, hallazgos y diagnóstico del testbed en [BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md).
- **Benchmark v2 LIVE (2026-12-16):** corrida con Arnés 7.1.5 en modo `live`, DeepSeek, workspaces en `/tmp` y timeout de 300 s; resultados y diagnóstico en [BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md), con los informes crudos en [reports/](reports/README.md).
- **Benchmark v3 LIVE_LOOP (2026-12-16):** corrida `exp03-live` con el bucle cerrado `LIVE_REMOTE`, `seal_html_csp` y netns automático; resultados y comparación con exp02 en [BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md).
- **Benchmark v4 FINAL (2026-12-16):** corrida `exp04-live` (commit `f3e3fce`) con antitruncado, `runtime_samples` y contrato de Reset; tabla final y comparativa exp03 → exp04 en [BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md](BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md).
- **Benchmark v5 FINAL (2026-12-25):** corrida `exp05-live` (commit `00e9c8f`) con contrato AN-02 reforzado; `arnes7` acredita 4/4 en el primer intento y comparativa exp04 → exp05 en [BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md](BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md).
- **Auditoría M1 v1.8 Consolidada (2026-12-23):** especificación maestra de limpieza Pre-R0 (`PRE-01..PRE-05`) y paquete de auditoría independiente M1 (`G1..G6`, `R0..R9`) sobre el commit `8adf667` en [SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md](SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md). Estado: `INSUFFICIENT` (preparación documental).

## Estructura

| Carpeta / Archivo | Propósito |
|---|---|
| [SPEC_ARNES_7_1_5.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/SPEC_ARNES_7_1_5.md) | Especificación técnica del núcleo CORE (`files-json` y `sqlite-row`). |
| [SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md](SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md) | Especificación técnica consolidada v1.8 de limpieza de núcleo Pre-R0 y auditoría independiente M1 (`G1..G6`, `R0..R9`). |
| [BENCHMARK_CACHYOS.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/BENCHMARK_CACHYOS.md) | Guía de despliegue y ejecución de la suite comparativa A/B/C/D en Linux CachyOS. |
| [BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md) | Resultados de la ejecución A/B/C/D con DeepSeek y diagnóstico de los oráculos y del orquestador. |
| [BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md) | Resultados de la corrida v2 LIVE con Arnés 7.1.5, DeepSeek y 300 s; diagnóstico por brazo y límites de aislamiento. |
| [BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md) | Resultados de `exp03-live`: intentos/retornos del bucle cerrado, `seal_html_csp`, netns y comparativa exp02 vs exp03. |
| [BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md](BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md) | Resultados finales de `exp04-live`: tabla final 4/4 de mini-swe-agent, 3/4 de arnes7 y comparativa exp03 → exp04. |
| [BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md](BENCHMARK_CACHYOS_V5_FINAL_2026-12-25.md) | Resultados finales de `exp05-live`: 4/4 de arnes7 en el primer intento, 4/4 del artefacto de mini-swe-agent y comparativa exp04 → exp05. |
| [reports/](reports/README.md) | Copias crudas de los informes de ejecución (`COMPARATIVA_FINAL.md`, `benchmark_report.json`). |
| [ANTIGRAVITY_HANDOFF.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/ANTIGRAVITY_HANDOFF.md) | Guía de arranque y puerta de calidad obligatoria. |
| [CHANGELOG.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/CHANGELOG.md) | Historial cronológico de cambios, mejoras y correcciones. |
| [walkthroughs/](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/walkthroughs/README.md) | Walkthroughs detallados por fase o hito con evidencia de validación. |
| [improvements/](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/improvements/README.md) | Registro y plantilla de mejoras de arquitectura, rendimiento o DX. |
| [fixes/](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/fixes/README.md) | Registro de correcciones de fallos y enlace a su regresión ejecutable (`evals/regressions/`). |
| [plans/](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/plans/README.md) | Planes técnicos aprobados antes de cada fase de implementación. |

## Convenciones de Registro

1. **Todo cambio verificado** se anota en [CHANGELOG.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/CHANGELOG.md) bajo `Added`, `Changed` o `Fixed`.
2. **Cada fallo corregido** debe documentarse en `docs/fixes/` e incluir referencia a su caso de regresión ejecutable (Regla 5 de [AGENTS.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/AGENTS.md)).
3. **Cada fase o entrega** genera un documento en `docs/walkthroughs/` con archivos modificados y resultados reales de `ruff`, `black --check`, `mypy --strict` y `pytest -q`.
4. Usar formato de nombre `YYYY-MM-DD-titulo-kebab-case.md` para nuevos archivos en `walkthroughs/`, `improvements/`, `fixes/` y `plans/`.
