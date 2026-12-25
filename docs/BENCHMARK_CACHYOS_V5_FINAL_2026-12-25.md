# Resultados finales del benchmark v5 (exp05-live) — CachyOS + DeepSeek

- **Fecha:** 2026-12-25
- **Commit de código:** `00e9c8f` (merge M1; incluye el contrato AN-02 reforzado y la
  realimentación de física en `plugins/animation/live_runner.py`)
- **Schema del informe:** `2.0.0`
- **Modelo común:** `deepseek/deepseek-chat`
- **Modo Arnés 7:** `live`
- **Timeout por brazo:** 300 s
- **Exit code del proceso:** `0` (`arnes7` acreditó los cuatro criterios)

## 1. Entorno y comando

- `git pull --ff-only`: `8adf667` → `00e9c8f`.
- `uv sync --extra dev --extra visual`: correcto.
- `PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers` (Chromium 1259); `HOME`, `XDG_CONFIG_HOME`,
  `XDG_CACHE_HOME` y `XDG_DATA_HOME` redirigidos a directorios escribibles del workspace
  porque el montaje de `/home/ia` es de solo lectura.
- `DEEPSEEK_API_KEY` exportado al proceso, sin versionar; `OPENAI_API_BASE` apunta a
  `https://api.deepseek.com/v1`.
- Los binarios externos se pasan con ruta absoluta: el orquestador ejecuta cada brazo con
  `cwd` en su workspace temporal, por lo que una ruta relativa como
  `.local-bin/freehand` no se resuelve desde el repositorio.

```bash
uv run python -m evals.benchmarks.orchestrate_ab_suite \
  --output-dir evals/ab_runs/deepseek_cachyos_exp_05_live \
  --model deepseek/deepseek-chat \
  --api-base https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --arnes7-mode live \
  --timeout-seconds 300 \
  --freehand-bin "$PWD/.local-bin/freehand" \
  --miniswe-bin "$PWD/.local-bin/mini"
```

## 2. Puerta de calidad previa

- `ruff check src plugins tests scripts evals`: **All checks passed**
- `black --check --line-length 88 src plugins tests scripts evals`: **73 files would be left
  unchanged**
- `mypy --strict src plugins tests scripts evals`: **Success, no issues found in 73 source
  files**
- `pytest -q tests`: **87 passed** en 46.91 s

## 3. Tabla final oficial

Copia cruda en
[reports/2026-12-25-exp05-live/COMPARATIVA_FINAL.md](reports/2026-12-25-exp05-live/COMPARATIVA_FINAL.md):

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | evaluation_seconds | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `PASS` | `PASS` | `PASS` | `PASS` | 20.102 | 5.732 | LIVE_REMOTE closed-loop (deepseek/deepseek-chat, attempts=1, returns=0, passed=True) |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 300.013 | 0.000 | Timeout tras 300.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT` | `PASS` | `PASS` | `PASS` | `PASS` | 300.103 | 5.005 | Timeout tras 300.0s; artefacto evaluado |

El JSON completo está en
[reports/2026-12-25-exp05-live/benchmark_report.json](reports/2026-12-25-exp05-live/benchmark_report.json).
`freehand` volvió a quedar en `TIMEOUT` sin artefacto; `mini-swe-agent` quedó en
`TIMEOUT_WITH_ARTIFACT` y su artefacto acreditó los cuatro criterios.

## 4. Brazo `arnes7` LIVE_REMOTE

- **Intentos:** `attempts = 1`
- **Retornos `VERIFY -> BUILD`:** `verify_returns = 0`
- **`passed`:** `True`
- `generation_seconds = 20.102`; `evaluation_seconds = 5.732`.

El primer intento produjo directamente un HTML completo que acreditó los cuatro criterios:

- **AN-02 `PASS`:** 11 impactos, error máximo de energía `0.000000` y reposo alcanzado.
- **AN-03 `PASS`:** CSP sellada y sin hallazgos del escáner.
- **AN-04 `PASS`:** escritorio `1280x720` con 0 errores de consola/CSP, controles y avance
  verificados.
- **AN-05 `PASS`:** móvil `390x844` con 0 errores de consola/CSP, controles y avance
  verificados.

El refuerzo del contrato AN-02 introducido en M1 (`at_rest`, subpaso analítico de impacto y
realimentación explícita con `t_hit` y `v_rebound`) cerró el último fallo pendiente de
exp04-live y redujo el consumo del bucle de 3 intentos a 1.

## 5. Comparativa `exp04-live` → `exp05-live`

| Brazo | exp04-live | exp05-live | Cambio |
|---|---|---|---|
| `arnes7` | `EXECUTED`; 3/4 (`FAIL`, `PASS`, `PASS`, `PASS`); attempts=3, returns=2, passed=False; gen 42.664 / eval 4.137 | `EXECUTED`; **4/4**; attempts=1, returns=0, passed=True; gen 20.102 / eval 5.732 | El contrato AN-02 reforzado resolvió el último fallo: la pelota llega al reposo y el bucle converge en el primer intento. |
| `freehand` | `TIMEOUT`; 0/4 `SKIPPED`; gen 300.094 | `TIMEOUT`; 0/4 `SKIPPED`; gen 300.013 | Sin cambio; sigue sin escribir `bouncing_ball.html` dentro de 300 s. |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED_NOT_INSTALLED` | Sin cambio; sigue sin instalarse. |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT`; 4/4 PASS; gen 300.073 / eval 2.990 | `TIMEOUT_WITH_ARTIFACT`; 4/4 PASS; gen 300.103 / eval 5.005 | Mantiene los 4/4; su artefacto acredita 9 impactos y error máximo de energía 0.000105. |

### 5.1 Lectura de cierre

- `arnes7` en modo `live` acredita por primera vez los 4/4 en el primer intento: el único
  fallo que quedaba en exp04-live (AN-02, pelota sin reposo) está resuelto.
- `mini-swe-agent` mantiene 4/4 en su artefacto, aunque el proceso sigue agotando los
  300 s.
- `freehand` no produjo artefacto; `harness2` sigue no disponible.
- El exit code es `0` porque `arnes7` acredita los cuatro criterios.

## 6. Evidencia

- [COMPARATIVA_FINAL.md cruda](reports/2026-12-25-exp05-live/COMPARATIVA_FINAL.md)
- [benchmark_report.json crudo](reports/2026-12-25-exp05-live/benchmark_report.json)
- Informe anterior: [BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md](BENCHMARK_CACHYOS_V4_FINAL_2026-12-16.md)
- Artefactos completos de la sesión (HTML, capturas, DB y runtime):
  `evals/ab_runs/deepseek_cachyos_exp_05_live/`, sin versionar.
