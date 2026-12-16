# Resultados del benchmark v3 (exp03-live) — bucle cerrado LIVE_REMOTE en CachyOS

- **Fecha:** 2026-12-16
- **Commit de código:** `6d7a652` (Fase 4: bucle cerrado `LIVE_REMOTE`, `seal_html_csp`,
  AN-03 sobre atributos HTML, `TIMEOUT_WITH_ARTIFACT` y netns automático en Linux)
- **Schema del informe:** `2.0.0`
- **Entorno:** CachyOS, kernel `6.18.60-3-cachyos-lts`, Python 3.12.13 del `.venv`;
  Chromium 1259 en `.playwright-browsers/`
- **Modelo común:** `deepseek/deepseek-chat`
- **Modo Arnés 7:** `live`
- **Timeout por brazo:** 300 s
- **Exit code del proceso:** `1` (`main()` devuelve 1 porque `arnes7` live no acreditó
  los cuatro criterios)

## 1. Comando y entorno

```bash
uv run python -m evals.benchmarks.orchestrate_ab_suite \
  --output-dir evals/ab_runs/deepseek_cachyos_exp_03_live \
  --model deepseek/deepseek-chat \
  --api-base https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --arnes7-mode live \
  --timeout-seconds 300 \
  --freehand-bin .local-bin/freehand \
  --miniswe-bin .local-bin/mini
```

- `git pull --ff-only`: `15ad7b6` → `6d7a652`.
- `uv sync --extra dev --extra visual`: correcto.
- `DEEPSEEK_API_KEY` se exportó al proceso (sin versionar), junto con
  `OPENAI_API_BASE=https://api.deepseek.com/v1`.
- `PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers`; `HOME`/`XDG_*` en `/tmp` porque los
  directorios del usuario están en un montaje de solo lectura.

## 2. Puerta de calidad previa

Con el árbol de código limpio de reports generados:

- `ruff check src plugins tests scripts evals`: **All checks passed**
- `black --check --line-length 88 ...`: **50 files would be left unchanged**
- `mypy --strict src plugins tests scripts evals`: **Success, no issues in 50 source files**
- `pytest -q`: **50 passed** en 37.72 s

Nota operativa: si se dejan los reports sin versionar de `evals/ab_runs/`, el comando de
calidad los recorre porque incluye `evals/` y falla en Python generado por los agentes
(no en código del repositorio). Para esta validación se apartaron temporalmente esos
reportes y se restauraron antes de la corrida.

## 3. Tabla oficial

Copia cruda en
[reports/2026-12-16-exp03-live/COMPARATIVA_FINAL.md](reports/2026-12-16-exp03-live/COMPARATIVA_FINAL.md):

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | evaluation_seconds | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `NO_EVIDENCE` | `PASS` | `FAIL` | `FAIL` | 41.147 | 2.675 | LIVE_REMOTE closed-loop (deepseek/deepseek-chat, attempts=3, returns=2, passed=False) |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 300.110 | 0.000 | Timeout tras 300.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT` | `PASS` | `PASS` | `FAIL` | `FAIL` | 300.049 | 7.958 | Timeout tras 300.0s; artefacto evaluado |

El JSON completo está en
[reports/2026-12-16-exp03-live/benchmark_report.json](reports/2026-12-16-exp03-live/benchmark_report.json).
`freehand` quedó en `TIMEOUT` (sin artefacto), no en `TIMEOUT_WITH_ARTIFACT`.

## 4. Brazo `arnes7` en modo `live`

### 4.1 Intentos y retornos

- **`attempts = 3`**
- **`verify_returns = 2`**
- **`passed = False`**
- `generation_seconds = 41.147`; `evaluation_seconds = 2.675`.

El audit del `controller.db` confirma 3 llamadas `file.write_atomic` (`c-build-1..3`) y
2 transiciones `VERIFY -> BUILD`. El bucle agotó el máximo de 3 intentos sin converger.

### 4.2 `seal_html_csp` y `unshare --net`

| Componente | Resultado en esta corrida | Evidencia |
|---|---|---|
| `seal_html_csp` | **No funcional end-to-end** | El HTML final quedó truncado antes de cerrar el `<script>`. `seal_html_csp` no encontró scripts inline completos y dejó `script-src 'self'` sin hashes. Además, el HTML empieza con un fence ```` ```html ````; el `<meta CSP>` acaba fuera de `<head>` y Chromium lo ignora con un error de consola. |
| `unshare --net` | **Correcto** | `_can_use_linux_netns()` devolvió `True`; `unshare --net --map-root-user true` salió con `0`; el supervisor despachó las escrituras y verificaciones con `require_network_namespace=True` sin `SupervisorError`. |

El HTML final (13.3 KB) contiene:

- `` `const SAMPLES = SIM.samples;` `` en lugar de un array literal, por lo que AN-02
  devuelve `NO_EVIDENCE`;
- CSP `script-src 'self'` sin hashes; el navegador reporta que el `<meta>` está fuera de
  `<head>` y que la política se ignora;
- `window.__HARNESS_SCENE_STATE__` no llega a existir (el script está truncado/roto), de
  ahí `console_errors=1` y `progressed=False` en AN-04/AN-05;
- AN-03 del escáner da `PASS` porque no detecta el script inline incompleto ni la CSP
  fuera de `<head>`; es un **falso positivo del escáner**, no una CSP funcional.

**Veredicto final de los cuatro criterios:** AN-02 `NO_EVIDENCE`, AN-03 `PASS`,
AN-04 `FAIL`, AN-05 `FAIL` → **1/4**. El bucle cerrado no convergió.

## 5. Comparativa `exp02-live` vs `exp03-live`

Referencia exp02: [BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md)
y [reports/2026-12-16-exp02-live/](reports/2026-12-16-exp02-live/).

| Brazo | exp02-live | exp03-live | Diferencia clave |
|---|---|---|---|
| `arnes7` | `EXECUTED`; 0/4 (`NO_EVIDENCE`, `FAIL`, `FAIL`, `FAIL`); gen 8.806 / eval 3.847; una sola llamada | `EXECUTED`; 0/4 (`NO_EVIDENCE`, `PASS`, `FAIL`, `FAIL`); attempts=3, returns=2, passed=False; gen 41.147 / eval 2.675 | El bucle existe y reintenta, pero los BUILD se truncan; el `PASS` de AN-03 es falso positivo (CSP ignorada). Sigue sin acreditar los 4 criterios. |
| `freehand` | `TIMEOUT_PARTIAL`; 4/4 `PASS`; gen 300.053 / eval 10.645; artefacto de 91 717 bytes | `TIMEOUT`; 0/4 `SKIPPED`; gen 300.110 / eval 0.000; **sin artefacto** | Regresión de producción: con el nuevo contrato no escribió `bouncing_ball.html` en 300 s. El orquestador no persiste logs de la herramienta, así que la causa raíz no se puede determinar con la evidencia disponible. |
| `mini-swe-agent` | `TIMEOUT_PARTIAL`; 3/4 (AN-02 `FAIL`, AN-03/04/05 `PASS`); gen 300.059 / eval 3.585 | `TIMEOUT_WITH_ARTIFACT`; 3/4 (AN-02 `PASS`, AN-03 `PASS`, AN-04/05 `FAIL`); gen 300.049 / eval 7.958 | **El contrato explícito `y=2.0 -> 0.0` resolvió AN-02** (exp02 fallaba con `h_next=0.9650` frente a `0.8957`; exp03 pasa con 6 impactos, error máximo 0.000163 y reposo). Pero AN-04/05 pasaron a fallar porque su botón Reset deja `playing=True`. |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED_NOT_INSTALLED` | Sin cambios; no instalado. |

### 5.1 Por qué falla `mini-swe-agent` en AN-04/05

El oráculo exige que, tras pulsar Reset, `frameIndex == 0` y `playing == False`. En el
artefacto de exp03 la telemetría real observada es:

```text
inicial: frameIndex=23, t_s=0.230, playing=True
mid:     frameIndex=34, t_s=0.340, playing=False
reset:   frameIndex=0,  t_s=0.000, playing=True
```

`resetSim()` llama a `setPlaying(true)` y el handler de `#reset` también lo hace; por eso
`progressed=False`. No es un fallo de renderizado (0 errores de consola/CSP, controles
presentes y clicables): es una diferencia de semántica del botón Reset, que el enunciado
no especifica y que el oráculo sí exige.

## 6. Hallazgos

1. El bucle cerrado `LIVE_REMOTE` se ejecuta, contabiliza intentos y retornos y vuelve a
   `BUILD`, pero el límite de salida de 4096 tokens/llamada impide completar el HTML; el
   modelo agota el presupuesto antes de cerrar el `<script>`.
2. `seal_html_csp` solo sella scripts inline completos; con HTML truncado no añade hashes.
   Además `extract_html_document` no eliminó el fence inicial porque la respuesta estaba
   truncada, lo que dejó la CSP fuera de `<head>` y el escáner AN-03 la aceptó igualmente.
3. El netns automático sí funciona en Linux: se activó, `unshare --net --map-root-user`
   funcionó y el supervisor completó los despachos. Se aplica al supervisor de `arnes7`;
   los brazos externos siguen ejecutándose con `subprocess.run` directo sin netns.
4. El contrato `y` (altura libre de la base, reposo en 0.0) fue efectivo en
   `mini-swe-agent`: AN-02 pasó de `FAIL` a `PASS`.
5. Queda una ambigüedad de contrato en el estado de Reset (`playing=False` exigido por el
   oráculo) y una regresión de `freehand`, que no produjo artefacto dentro de 300 s.

## 7. Evidencia

- [COMPARATIVA_FINAL.md cruda](reports/2026-12-16-exp03-live/COMPARATIVA_FINAL.md)
- [benchmark_report.json crudo](reports/2026-12-16-exp03-live/benchmark_report.json)
- Informe anterior: [BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V2_LIVE_RESULTADOS_2026-12-16.md)
- Artefactos completos de la sesión (HTML, capturas, DB y logs de runtime):
  `evals/ab_runs/deepseek_cachyos_exp_03_live/`, sin versionar.
