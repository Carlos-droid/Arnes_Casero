# G1 — Nota de Baseline Histórico y Estado de Evidencia

- **Fecha:** 2026-12-25
- **Proyecto:** Arnés 7.1.5 (`contract_version: 2.0.0`)
- **Commit actual de referencia:** `cd8279d` (`feat/frontier-package-observability-m1`)
- **Estado formal G1:** `INSUFFICIENT` (sin fabricación de `PASS`)

## Qué existe en el historial de Git actual

El repositorio actual contiene la línea evolutiva desde Arnés 7.1.5 (Fases 1–5, benchmarks `exp02..exp04`, Pre-R0 `75ed903`, y `FrontierPackage` + observabilidad `cd8279d`):

- `75ed903` — `feat: Pre-R0 core decoupling, M1 audit package, and G4 adversarial suite`
- `cd8279d` — `feat: add FrontierPackage v1, telemetry, vertical CORE E2E, and M1 evidence`

## Qué falta para acreditar `G1 = PASS`

Según [SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md](../SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md), `G1` exige:

1. `original_v0_1_source` y `original_v0_1_tests` con su `original_sha256` verificable, **o bien** una excepción formal firmada (`approved_exception_or_diff`) aprobada por el responsable independiente (**R1**).
2. `original_execution_log` y `adapted_execution_log` + `case_comparison` sobre casos equivalentes.

## Acción recomendada para el Aprobador / Revisor (R1/R3)

- Si existen los fuentes/tests históricos `v0.1` en un archivo externo, adjuntarlos en modo solo lectura con SHA-256 en `G1-E01..E03` y ejecutar la comparativa.
- Si `v0.1` no está disponible como paquete ejecutable, emitir y firmar formalmente la excepción `G1-E07` (`approved_exception_or_diff`) fijando `75ed903` / `cd8279d` como baseline de regresión desde M1 en adelante.
