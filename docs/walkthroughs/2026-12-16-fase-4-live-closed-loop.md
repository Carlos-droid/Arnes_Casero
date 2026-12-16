# Walkthrough — Fase 4: Bucle Cerrado `LIVE_REMOTE` (`PLAN -> BUILD -> VERIFY -> return -> BUILD`)

- **Fecha:** 2026-12-16
- **Estado:** Completada y verificada

## Cambios Realizados
1. **Sellado determinista de CSP SHA-256 ([oracles.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/plugins/animation/oracles.py)):**
   - Añadido `seal_html_csp(html_doc)` para calcular los hashes SHA-256 reales de cada `<script>` inline sin depender de que el LLM calcule hashes en texto plano, manteniendo intacta la validación `AN-03` contra CDNs, `eval` y manejadores `on*`.
2. **Bucle cerrado gobernado ([live_agent.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/live_agent.py)):**
   - `LiveAnimationRunner`:
     - `PLAN`: reserva de presupuesto con `reserve_llm_turn` y validación `AN-01` de `SceneSpec` sin escrituras.
     - `BUILD -> VERIFY -> BUILD` (hasta `max_attempts`): genera HTML con `OpenAICompatibleClient`, sella CSP con `seal_html_csp`, escribe vía `HarnessController.execute_tool_call("file.write_atomic")` + `ExecutionSupervisor`, evalúa con oráculos reales `AN-02..AN-05` y, si hay fallos, retorna a `BUILD` (`record_verify_return`) inyectando el diagnóstico exacto.
     - Emite `VerificationReport` firmado en modo `ExecutionMode.LIVE_REMOTE`.
3. **Integración en benchmark ([orchestrate_ab_suite.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/evals/benchmarks/orchestrate_ab_suite.py)):**
   - `--arnes7-mode live` usa ahora `LiveAnimationRunner` con bucle de reparación en lugar de una sola llamada *one-shot*.
4. **Prueba de integración real sin mocks ([test_live_closed_loop.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/tests/integration/test_live_closed_loop.py)):**
   - Servidor HTTP local real + Playwright + `SemanticVerifier` + `CampaignAggregator`: verifica recuperación tras fallo en intento 1 (`verify_returns == 1`), 4/4 `PASS` en intento 2 y emisión de `CampaignReport` con **`core = ACCEPTED` y `live = ACCEPTED`**.

## Validación
- `uv run ruff check src plugins tests scripts evals`: `All checks passed!`
- `uv run black --check --line-length 88 src plugins tests scripts evals`: sin diferencias.
- `uv run mypy --strict src plugins tests scripts evals`: 0 errores.
- `uv run pytest -q`: **50 passed**.
