# Resultados finales del benchmark v4 (exp04-live) — CachyOS + DeepSeek

- **Fecha:** 2026-12-16
- **Commit de código:** `f3e3fce` (antitruncado 8192 tokens, CSP en `<head>`, `runtime_samples`
  para AN-02 y contrato de Reset)
- **Schema del informe:** `2.0.0`
- **Modelo común:** `deepseek/deepseek-chat`
- **Modo Arnés 7:** `live`
- **Timeout por brazo:** 300 s
- **Exit code del proceso:** `1` (`main()` devuelve 1 porque `arnes7` live no acreditó
  los cuatro criterios)

## 1. Entorno y comando

- `git pull --ff-only`: `91ec108` → `f3e3fce`.
- `uv sync --extra dev --extra visual`: correcto.
- `PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers` (Chromium 1259); `HOME`/`XDG_*` en
  `/tmp` por el montaje de solo lectura; `DEEPSEEK_API_KEY` y
  `OPENAI_API_BASE=https://api.deepseek.com/v1` exportados al proceso, sin versionar.

```bash
uv run python -m evals.benchmarks.orchestrate_ab_suite \
  --output-dir evals/ab_runs/deepseek_cachyos_exp_04_live \
  --model deepseek/deepseek-chat \
  --api-base https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --arnes7-mode live \
  --timeout-seconds 300 \
  --freehand-bin .local-bin/freehand \
  --miniswe-bin .local-bin/mini
```

## 2. Tabla final oficial

Copia cruda en
[reports/2026-12-16-exp04-live/COMPARATIVA_FINAL.md](reports/2026-12-16-exp04-live/COMPARATIVA_FINAL.md):

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | evaluation_seconds | Notas |
|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `FAIL` | `PASS` | `PASS` | `PASS` | 42.664 | 4.137 | LIVE_REMOTE closed-loop (deepseek/deepseek-chat, attempts=3, returns=2, passed=False) |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 300.094 | 0.000 | Timeout tras 300.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT` | `PASS` | `PASS` | `PASS` | `PASS` | 300.073 | 2.990 | Timeout tras 300.0s; artefacto evaluado |

El JSON completo está en
[reports/2026-12-16-exp04-live/benchmark_report.json](reports/2026-12-16-exp04-live/benchmark_report.json).
`freehand` volvió a quedar en `TIMEOUT` sin artefacto; `mini-swe-agent` quedó en
`TIMEOUT_WITH_ARTIFACT` y su artefacto acreditó los cuatro criterios.

## 3. Brazo `arnes7` LIVE_REMOTE

- **Intentos:** `attempts = 3`
- **Retornos `VERIFY -> BUILD`:** `verify_returns = 2`
- **`passed`:** `False`
- `generation_seconds = 42.664`; `evaluation_seconds = 4.137`.

El tercer intento produjo un HTML completo con `</html>`, CSP sellada y visualización
funcional:

- CSP en `<head>` con `script-src 'self' 'sha256-1lCh8rrkPyG4sLvYYhkFoxXshoWCHUPxu8ew6eVcDK8='`;
  el hash coincide con el script inline y el navegador no reportó violaciones CSP.
- AN-03 `PASS`, AN-04 `PASS`, AN-05 `PASS` (0 errores de consola/CSP, controles y avance
  verificados en ambos viewports).
- `seal_html_csp` funcionó correctamente en el intento completo: el hash de la CSP coincide
  con el token calculado del script inline.
- El netns automático sigue operativo: `_can_use_linux_netns() == True`, y el supervisor
  completó los despachos sin error.

Sin embargo, **AN-02 falla**: las muestras runtime (`window.__HARNESS_SAMPLES__`, 361
muestras) terminan en `t_s=6` con `y_m=0` y `vy_mps≈-29.27 m/s`; la pelota no queda en
reposo. El oráculo informa: «La pelota no alcanzó el estado de reposo dentro de
duration_s». El bucle consumió sus 3 intentos sin corregir ese punto.

**Veredicto final:** AN-02 `FAIL`, AN-03 `PASS`, AN-04 `PASS`, AN-05 `PASS` → **3/4**.

## 4. Comparativa `exp03-live` → `exp04-live`

| Brazo | exp03-live | exp04-live | Cambio |
|---|---|---|---|
| `arnes7` | `EXECUTED`; 1/4 (`NO_EVIDENCE`, `PASS`, `FAIL`, `FAIL`); attempts=3, returns=2, passed=False; gen 41.147 / eval 2.675 | `EXECUTED`; 3/4 (`FAIL`, `PASS`, `PASS`, `PASS`); attempts=3, returns=2, passed=False; gen 42.664 / eval 4.137 | Mejora de 1/4 a 3/4: el tercer intento ya es un HTML completo con CSP sellada y visualización correcta. AN-02 pasa de `NO_EVIDENCE` a `FAIL` porque ahora hay muestras, pero no termina en reposo (`vy≈-29.27 m/s` en t=6). El bucle no converge. |
| `freehand` | `TIMEOUT`; 0/4 `SKIPPED`; sin artefacto; gen 300.110 | `TIMEOUT`; 0/4 `SKIPPED`; sin artefacto; gen 300.094 | Sin cambio. No escribió `bouncing_ball.html` dentro de 300 s; el orquestador no conserva logs de la herramienta. |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED_NOT_INSTALLED` | Sin cambio; sigue sin instalarse. |
| `mini-swe-agent` | `TIMEOUT_WITH_ARTIFACT`; 3/4 (`AN-02 PASS`, `AN-03 PASS`, `AN-04 FAIL`, `AN-05 FAIL`); gen 300.059 / eval 3.585 | `TIMEOUT_WITH_ARTIFACT`; **4/4 PASS**; gen 300.073 / eval 2.990 | El contrato de Reset (`#reset -> frameIndex=0, t_s=0, playing=false`) resolvió AN-04/05; AN-02 ya había pasado en exp03 tras fijar `y=2.0 -> 0.0`. El artefacto acredita los 4 criterios aunque el proceso agota el timeout. |

### 4.1 Lectura de cierre

- La cadena `exp02 -> exp03 -> exp04` muestra que el contrato explícito de física
  (`y=2.0 -> 0.0`) resolvió AN-02 en `mini-swe-agent`, y que el contrato explícito de
  Reset resolvió AN-04/05 en exp04. `mini-swe-agent` es el único brazo cuyo artefacto
  acredita 4/4.
- `arnes7` live mejoró de 0/4 (exp02), a 1/4 (exp03), a 3/4 (exp04). El único fallo
  restante es físico: el simulador generado no lleva la pelota al reposo.
- `freehand` no produjo artefacto en exp03 ni exp04; `harness2` sigue no disponible.
- El exit code sigue siendo 1 porque el brazo `arnes7` no acredita los cuatro criterios;
  esto no impide que se escriban `COMPARATIVA_FINAL.md` y `benchmark_report.json`.

## 5. Evidencia

- [COMPARATIVA_FINAL.md cruda](reports/2026-12-16-exp04-live/COMPARATIVA_FINAL.md)
- [benchmark_report.json crudo](reports/2026-12-16-exp04-live/benchmark_report.json)
- Informe anterior: [BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_V3_LIVE_LOOP_RESULTADOS_2026-12-16.md)
- Artefactos completos de la sesión (HTML, capturas, DB y runtime):
  `evals/ab_runs/deepseek_cachyos_exp_04_live/`, sin versionar.
