# Instrucciones de trabajo para Antigravity (Arnés 7.1.5)

1. Lee `docs/SPEC_ARNES_7_1_5.md` y `AGENTS.md` antes de modificar código.
2. Verifica que todos los archivos del núcleo (`crypto.py`, `contracts.py`, `canonical/`, `store.py`, `acceptance.py`, `policy.py`, `supervisor.py`, `worker.py`, `recovery.py`, `controller.py`, `oracles/g02.py`, `verifier.py`, `aggregator.py`, `promotion.py`) estén colocados en `src/harness7/`.
3. Ejecuta `python scripts/gen_schemas.py` para materializar los 15 JSON Schema 2020-12 en `schemas/`.
4. Ejecuta la puerta de calidad obligatoria:
   - `ruff check src plugins tests scripts`
   - `black --check --line-length 88 src plugins tests scripts`
   - `mypy --strict src plugins tests scripts`
   - `pytest -q`
5. Solo cuando CORE esté en verde (`V-01..V-14`, `A-01..A-04`, `PG-01..PG-05`), implementa el plugin `plugins/animation/` (Three.js empaquetado localmente sin CDN + Playwright móvil `390x844`).
