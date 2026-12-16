# Plan Fase 2: Cierre Completo de CORE (`files-json` y `sqlite-row`)

- **Fecha:** 2026-12-12
- **Estado:** Aprobado y ejecutado

## Decisiones de Diseño Acordadas
1. **Mapeo canónico 7.1.5 + `SPEC_ARNES_7_1_5.md`**: `G-01`, `G-05`, `R-01`, `R-02`, `R-03`, `S-01` y catálogo completo de 15 criterios CORE.
2. **Nuevos `ArtifactKind` firmados**: `AUDIT_LOG_SNAPSHOT`, `RUNTIME_SNAPSHOT`, `RECONCILIATION_RECORD` y `REGRESSION_RECORD`, con sus JSON Schema 2020-12 generados por `scripts/gen_schemas.py`.
3. **Superficie SQLite restringida en `worker.py`**: solo `sqlite.read_projection` y `sqlite.mutate_rows` (DML parametrizado en `BUILD`, bloqueando `ATTACH`, `PRAGMA`, DDL y multi-statement).
4. **Aprendizaje gobernado (`learning.py`)**: incidentes en SQLite fuera del espacio editable, regresiones deterministas en `evals/regressions/<regression_id>.json` y `error_memory.json` estrictamente `advisory_only=true`.

## Resultado
Plan ejecutado íntegramente y verificado en [2026-12-12-fase-2-cierre-core.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/walkthroughs/2026-12-12-fase-2-cierre-core.md).
