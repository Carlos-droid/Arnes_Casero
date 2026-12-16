# Fix: Aislamiento de Workspaces del Benchmark v2, Falsos Positivos AN-03 y `TIMEOUT_PARTIAL`

- **Fecha:** 2026-12-16
- **Criterio / Regla:** `AN-03`, `AN-04`, `AN-05`, Regla 5 (`AGENTS.md`)
- **Regresión ejecutable:**
  - `tests/visual/test_animation_visual.py::test_an03_allows_js_comments_and_local_threejs_with_sha256`
  - `tests/integration/test_benchmark_orchestrator.py::test_workspaces_isolated_outside_repo_and_timeout_partial_evaluated`
  - `tests/integration/test_benchmark_orchestrator.py::test_live_remote_client_policy_and_real_http_loopback`

## Síntoma y Causa Raíz
1. En la ejecución en CachyOS (`BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md`), `freehand` leyó los oráculos del repositorio porque su workspace estaba dentro del propio árbol git.
2. `_EXTERNAL_URL_RE` en `plugins/animation/oracles.py` marcaba comentarios JS `//` como URLs externas y rechazaba `<script src="./three.min.js">` local.
3. El orquestador descartaba `bouncing_ball.html` al saltar `TimeoutExpired` y no exponía `--model` ni modo `LIVE_REMOTE` para `arnes7`.

## Solución
- Se limpiaron comentarios JS antes de validar URLs externas y se permitió `<script src="./three.min.js">` local cuando `script-src` incluye `'self'` y el SHA-256 coincide con `THREE_JS_PINNED_SHA256`.
- Se normalizaron alias semánticos de telemetría en `verify_visual_playwright` y se explicitó el esquema exacto en `DEFAULT_GOAL`.
- Se movieron los workspaces a `tempfile.mkdtemp(prefix="arnes7_bench_")` fuera de `REPO_ROOT`, se actualizaron las plantillas CLI de `freehand` y `mini-swe-agent`, se añadió `TIMEOUT_PARTIAL` y se creó `src/harness7/adapters/llm_remote.py` (stdlib-only) con soporte `--arnes7-mode live` y `--model`.

## Verificación
- `uv run ruff check src plugins tests scripts evals`
- `uv run black --check --line-length 88 src plugins tests scripts evals`
- `uv run mypy --strict src plugins tests scripts evals`
- `uv run pytest -q`
