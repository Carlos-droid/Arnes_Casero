# Registro de Correcciones (Fixes)

Documenta aquí los fallos detectados y su solución. Según la **Regla 5** de [AGENTS.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/AGENTS.md):
> Todo fallo corregido deja un caso de regresión ejecutable; solo una laguna de política añade una regla.

## Índice
- [2026-12-12 — Compatibilidad Windows en fsync de directorios y límites de subproceso](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/fixes/2026-12-12-windows-compat-worker-promotion.md)
- [2026-12-16 — Aislamiento de Workspaces del Benchmark v2, Falsos Positivos AN-03 y TIMEOUT_PARTIAL](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/fixes/2026-12-16-benchmark-v2-aislamiento-y-an03.md)

## Plantilla (`YYYY-MM-DD-titulo.md`)

```markdown
# Fix: <Título>
- **Fecha:** YYYY-MM-DD
- **Criterio / Regla:** <ej. R-01, G-06a>
- **Regresión ejecutable:** `<ruta en evals/regressions/ o tests/>`

## Síntoma y Causa Raíz
Qué falló y por qué.

## Solución
Cambios realizados en el código.

## Verificación
Comandos ejecutados y resultado tras el fix.
```
