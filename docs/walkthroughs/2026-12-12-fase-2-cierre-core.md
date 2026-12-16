# Walkthrough — Fase 2: Cierre Completo de CORE (`files-json` y `sqlite-row`)

- **Fecha:** 2026-12-12
- **Estado:** Completada y verificada

## Cambios Realizados
1. **Especificación, Contratos y Esquemas:**
   - [SPEC_ARNES_7_1_5.md](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/docs/SPEC_ARNES_7_1_5.md)
   - Nuevos modelos en [contracts.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/contracts.py): `AuditLogSnapshot`, `RuntimeSnapshot`, `ReconciliationRecord` y `RegressionRecord`.
   - [gen_schemas.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/scripts/gen_schemas.py): 19 esquemas JSON Schema 2020-12 en `schemas/`.
2. **Adaptadores, Observadores Independientes y Worker SQLite:**
   - [files.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/adapters/files.py): `FileWorkingCopyAdapter` y `FileStateObserver` (`file-bytes/1`).
   - [sqlite.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/adapters/sqlite.py): `validate_dml_statement`, `SqliteWorkingCopyAdapter` y `SqliteStateObserver` (`sqlite-row/1`).
   - [worker.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/worker.py): herramientas `sqlite.read_projection` y `sqlite.mutate_rows`.
   - [policy.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/policy.py): validación anti-escape y whitelist de `db_path`.
   - [controller.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/controller.py): `export_audit_snapshot`, `export_runtime_snapshot` y `export_reconciliation_record`.
3. **Evidencia y Aprendizaje Gobernado:**
   - [evidence.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/evidence.py): `EvidenceEmitter`.
   - [learning.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/learning.py): `LearningRegistry`, `run_regression_case` y `error_memory.json` (`advisory_only=true`).
4. **Oráculos CORE y Suites Reales Sin Mocks:**
   - [core_oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/oracles/core_oracles.py) y [verifier.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/verifier.py).
   - [test_core_e2e_integration.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/integration/test_core_e2e_integration.py): flujo E2E real + `CampaignReport` firmado con `core = ACCEPTED` y `live = INSUFFICIENT`.
   - [test_sandbox_security.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/security/test_sandbox_security.py): aislamiento de rutas, entorno sin secretos y bloqueo SQLite `ATTACH`/`PRAGMA`/DDL.

## Validación
- `uv run python scripts/gen_schemas.py`: 19 esquemas generados.
- `uv run ruff check src plugins tests scripts`: `All checks passed!`
- `uv run black --check --line-length 88 src plugins tests scripts`: `34 files would be left unchanged.`
- `uv run mypy --strict src plugins tests scripts`: `Success: no issues found in 34 source files`
- `uv run pytest -q`: **`36 passed in 10.34s`**
