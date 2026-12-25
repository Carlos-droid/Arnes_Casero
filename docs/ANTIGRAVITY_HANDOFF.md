# Instrucciones de trabajo para Antigravity (Arnés 7.1.5)

1. Lee [SPEC_ARNES_7_1_5.md](SPEC_ARNES_7_1_5.md), [SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md](SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md) y [AGENTS.md](../AGENTS.md) antes de modificar código.
2. Verifica que el núcleo agnóstico en `src/harness7/` no importe `plugins.*` (`tests/architecture/test_core_is_domain_agnostic.py`).
3. Ejecuta `.venv\Scripts\python.exe scripts/gen_schemas.py` para materializar los **23 JSON Schema 2020-12** en `schemas/` (incluyendo `frontierpackage-1.0.0.schema.json`).
4. Ejecuta la puerta de calidad obligatoria (compatible offline en Windows):
   - `.venv\Scripts\python.exe scripts/audit_m1_tools.py checksums --verify`
   - `.venv\Scripts\ruff.exe check src plugins tests scripts evals`
   - `.venv\Scripts\black.exe --check --line-length 88 src plugins tests scripts evals`
   - `.venv\Scripts\mypy.exe --strict src plugins tests scripts evals`
   - `.venv\Scripts\pytest.exe -q`
5. Para ejecutar una vertical gobernada desde un paquete frontera → arnés:
   - `.venv\Scripts\python.exe -m harness7.cli --frontier-package <ruta.json> --work-dir <work> --telemetry-dir <tel_fuera_de_work> --runtime antigravity`
6. Para generar evidencia local M1 (G2/G4/G5) y congelar `R0` fuera de `audit/m1/`:
   - `.venv\Scripts\python.exe scripts/generate_m1_evidence.py`
   - `.venv\Scripts\python.exe scripts/audit_m1_tools.py freeze-r0`
