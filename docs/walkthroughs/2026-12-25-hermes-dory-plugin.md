# Walkthrough — Plugin `hermes_dory` (`HERMES-DORY-01` / `DORY-PILOT-01`)

- **Fecha:** 2026-12-25
- **Rama:** `feat/hermes-dory-plugin` (sobre `0e3cb2c`)
- **Nivel de aceptación:** `advisory_structural` (integración T08 reservada a HD-T12)
- **Impacto en núcleo (`src/harness7/`):** **0 archivos modificados**

## Contenido añadido
- `plugins/hermes_dory/`: `__init__.py`, `ontology.json`, `ontology.py`, `manifest.json`, `schema.py`, `oracles.py`, `fixer.py`, `runner.py`, `README.md`
- `evals/regressions/`: `REG-005-hermes-dory-reject-network.json`, `REG-006-hermes-dory-digest-mismatch.json`
- `tests/`: `test_hermes_dory_ontology.py`, `test_hermes_dory_manifest.py`, `test_hermes_dory_schema.py`, `test_hermes_dory_oracles.py`, `test_hermes_dory_fixer.py`, `test_hermes_dory_pilot.py`, y despachador actualizado en `test_regressions_suite.py`
- `scripts/run_dory_pilot_empirical.py` (`E-HD-1..E-HD-4`)
