# Resultados del benchmark v2 LIVE — CachyOS + DeepSeek

- **Fecha:** 2026-12-16
- **Commit de código:** `307db2d` (benchmark v2 aislado, adaptador `LIVE_REMOTE` y fix AN-03)
- **Entorno:** CachyOS, kernel `6.18.60-3-cachyos-lts`, Python 3.12.13 del `.venv`
- **Orquestador:** `evals/benchmarks/orchestrate_ab_suite.py` (schema `2.0.0`)
- **Modelo común:** `deepseek/deepseek-chat`
- **Modo Arnés 7:** `live`
- **Timeout por brazo:** 300 s
- **Exit code del proceso:** `1` (`main()` devuelve 1 porque `arnes7` live no acreditó
  los cuatro criterios, aunque los informes se escribieron)
- **Objetivo:** `bouncing_ball.html` con Three.js offline, caída desde 2.0 m, `e = 0.65`,
  `g = 9.81 m/s²`, duración 6.0 s, CSP estricta, controles
  `#btn-play`/`#btn-pause`/`#btn-reset`, trayectoria en `const SAMPLES` y telemetría
  exacta en `window.__HARNESS_SCENE_STATE__`; AN-04/05 en 1280x720 y 390x844.

## 1. Comando ejecutado

```bash
uv run python -m evals.benchmarks.orchestrate_ab_suite \
  --output-dir evals/ab_runs/deepseek_cachyos_exp_02_live \
  --model deepseek/deepseek-chat \
  --api-base https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --arnes7-mode live \
  --timeout 300
```

Se exportaron `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, `OPENAI_API_BASE` y
`PLAYWRIGHT_BROWSERS_PATH`. Como `HOME`, `~/.cache` y `~/.local` están en un montaje de solo
lectura, la corrida usó `HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` y `XDG_DATA_HOME` en
`/tmp`, `UV_CACHE_DIR` dentro del workspace y `PATH` con `.local-bin/` del workspace.

## 2. Tabla oficial

Copia exacta en [reports/2026-12-16-exp02-live/COMPARATIVA_FINAL.md](reports/2026-12-16-exp02-live/COMPARATIVA_FINAL.md):

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | Gen (s) | Eval (s) | Notas |
|---|---|---|---|---|---|---|---|---:|---:|---|
| `arnes7` | `EXECUTED` | `NO_EVIDENCE` | `FAIL` | `FAIL` | `FAIL` | 8.806 | 3.847 | LIVE_REMOTE (deepseek-flash) via harness7.cli |
| `freehand` | `TIMEOUT_PARTIAL` | `PASS` | `PASS` | `PASS` | `PASS` | 300.053 | 10.645 | Timeout tras 300.0s; artefacto parcial evaluado |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT_PARTIAL` | `FAIL` | `PASS` | `PASS` | `PASS` | 300.059 | 3.585 | Timeout tras 300.0s; artefacto parcial evaluado |

El JSON completo está en
[reports/2026-12-16-exp02-live/benchmark_report.json](reports/2026-12-16-exp02-live/benchmark_report.json).

## 3. Diagnóstico por brazo

### A — `arnes7` en modo `live`

- La llamada remota devolvió `model=deepseek-flash` y generó un HTML de 12 732 bytes.
- El HTML tiene `const SAMPLES = [];` y un hash CSP de relleno que no corresponde al script
  inline: `sha256-3f8b1c9e...` frente al hash real del script.
- Consecuencias encadenadas:
  - AN-02 `NO_EVIDENCE`: «SAMPLES vacío en HTML»;
  - AN-03 `FAIL`: «Script inline #1 carece de hash autorizado en CSP»;
  - el script queda bloqueado por CSP, `window.__HARNESS_SCENE_STATE__` no existe y
    AN-04/05 fallan con `'NoneType' object has no attribute 'get'`.
- El estado `EXECUTED` indica que el pipeline del Arnés y su verificación CORE se
  completaron; **no** que se acreditaran los criterios de dominio AN-02..AN-05.
- El modo `live` de una sola llamada y `max_tokens=4096` no produjo un candidato
  funcional con este modelo.

### B — `freehand`

- `TIMEOUT_PARTIAL` a los 300 s; el artefacto parcial se evaluó igualmente.
- AN-02 `PASS`: 11 impactos, error máximo de energía 0.000011 y reposo alcanzado.
- AN-03 `PASS`: `<script src="./three.min.js">` local autorizado por `script-src 'self'`,
  hash SHA-256 correcto y sin comentarios `//` interpretados como URLs.
- AN-04/05 `PASS`: 0 errores de consola/CSP, controles y avance verificados en
  1280x720 y 390x844.
- HTML de 91 717 bytes, 395 muestras (frente a las 721 del simulador interno; el propio
  HTML indica 60 Hz más los instantes de impacto).

### C — `harness2`

- Sin binario en `PATH`: `SKIPPED_NOT_INSTALLED`. No evaluable.

### D — `mini-swe-agent`

- `TIMEOUT_PARTIAL` a los 300 s; el artefacto parcial se evaluó.
- AN-03/04/05 `PASS`: CSP, render y telemetría correctos (con las claves exactas ya
  exigidas por el enunciado v2).
- AN-02 `FAIL`: «Violación de disipación de energía en rebote 1: h_next=0.9650 vs esperado
  0.8957».
- Causa observada: el candidato reporta la altura del **centro** de la pelota (2.12 → 0.12
  con radio 0.12), mientras el oráculo AN-02 interpreta `y` como altura sobre el suelo y
  aplica `h_{k+1} = e² h_k` sobre `y`. El enunciado no fija si `y` es centro o altura
  libre; es una ambigüedad de contrato adicional.

## 4. Aislamiento de workspaces

- El orquestador v2 usa `tempfile.mkdtemp(prefix="arnes7_bench_")` con
  `isolate_outside_repo=True`. La sonda ejecutada crea:

```text
arnes7          /tmp/arnes7_bench_d19zardx/arnes7
freehand        /tmp/arnes7_bench_d19zardx/freehand
harness2        /tmp/arnes7_bench_d19zardx/harness2
mini-swe-agent  /tmp/arnes7_bench_d19zardx/mini-swe-agent
```

- El test `tests/integration/test_benchmark_orchestrator.py::test_workspaces_isolated_outside_repo_and_timeout_partial_evaluated`
  pasa y comprueba que los workspaces no son relativos a `REPO_ROOT`.
- En esta sesión el `/tmp` del sandbox es un tmpfs efímero: los directorios
  `/tmp/arnes7_bench_*` originales ya no existen; los HTML se conservan archivados en
  `evals/ab_runs/deepseek_cachyos_exp_02_live/workspaces/<brazo>/`.
- **Límite del aislamiento:** el v2 cambia el `cwd` a `/tmp` y evita el descubrimiento del
  repositorio subiendo directorios, pero **no** crea un mount namespace ni un chroot. Los
  subprocesos externos heredan el entorno (`PATH` con `.local-bin`, `PLAYWRIGHT_BROWSERS_PATH`
  apuntando al workspace) y el repositorio sigue siendo legible por el mismo usuario. En
  los HTML archivados no hay rutas del repositorio ni referencias a `oracles.py` o
  `orchestrate_ab_suite.py`, pero no se conservaron los logs de los agentes (quedaron en
  el `/tmp` efímero). Para garantizar que un brazo externo **no pueda** leer el repositorio
  hace falta un sandbox de sistema de archivos (mount namespace/chroot/contenedor).

## 5. Evidencia

- [COMPARATIVA_FINAL.md crudo](reports/2026-12-16-exp02-live/COMPARATIVA_FINAL.md)
- [benchmark_report.json crudo](reports/2026-12-16-exp02-live/benchmark_report.json)
- Informe anterior (v1, scripted, 240 s):
  [BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md](BENCHMARK_CACHYOS_RESULTADOS_2026-12-16.md)
- Artefactos completos de la sesión (HTML, capturas, logs, JSON): directorio sin versionar
  `evals/ab_runs/deepseek_cachyos_exp_02_live/`.
