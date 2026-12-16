# Resultados del benchmark comparativo A/B/C/D — CachyOS + DeepSeek

- **Fecha:** 2026-12-16
- **Entorno:** CachyOS, kernel `6.18.60-3-cachyos-lts`, Python 3.12.13 en el `.venv` del proyecto
- **Repositorio base:** commit `6b020a6` (`arnes7` 7.1.5)
- **Orquestador:** `evals/benchmarks/orchestrate_ab_suite.py`
- **Modelo solicitado:** `deepseek/deepseek-chat` (DeepSeek; `deepseek-chat` es alias de `deepseek-flash`)
- **Objetivo común:** `bouncing_ball.html` con Three.js offline, caída desde 2.0 m, `e = 0.65`,
  `g = 9.81 m/s²`, duración 6.0 s, CSP estricta, controles `#btn-play`/`#btn-pause`/`#btn-reset`
  y telemetría en `window.__HARNESS_SCENE_STATE__`; verificación en 1280x720 y 390x844.

## 1. Resumen ejecutivo

La ejecución reproduce el pipeline completo, pero **no permite una comparación A/B/C/D
válida sin adaptaciones**: el comando con `--model` no es aceptado por el orquestador, las
plantillas de CLI externas no coinciden con FreeHand 0.1.5 ni con mini-swe-agent 2.4.6 y los
oráculos exigen contratos que el enunciado no declara (`const SAMPLES` y claves exactas de
telemetría).

Con adaptadores CLI externos al repositorio, DeepSeek y un límite de 240 s por brazo:

- solo `arnes7` acredita los cuatro criterios en la tabla oficial;
- `freehand` y `mini-swe-agent` superan el límite de 240 s, aunque ambos ya habían escrito su
  `bouncing_ball.html`; el orquestador descarta ese artefacto y no lo evalúa;
- `harness2` no está instalado (`SKIPPED_NOT_INSTALLED`);
- la evaluación post-hoc de los artefactos con los mismos oráculos da `freehand` 4/4 y
  `mini-swe-agent` 0/4 (AN-02 `NO_EVIDENCE`, AN-03/04/05 `FAIL`).

El resultado debe leerse como **diagnóstico de testbed**, no como ranking definitivo de
arneses.

## 2. Preparación del entorno

1. No existía ningún `.venv` previo (ni nativo ni heredado de Windows). Se creó un entorno
   Linux con Python 3.12.13 mediante `uv sync --extra dev --extra visual`.
2. `uv run playwright install chromium` no pudo escribir en `~/.cache/ms-playwright`
   (solo lectura). Se instaló Chromium 1259 en `.playwright-browsers/` y se verificó WebGL
   con SwiftShader (`webgl: True`).
3. Antes de instalar nada, `freehand`, `harness2` y `mini` no estaban en `PATH`:
   - `freehand-ai 0.1.5` instalado con `uv tool install git+https://github.com/microsoft/FreeHand`;
   - `mini-swe-agent 2.4.6` instalado con `uv tool install mini-swe-agent`;
   - `harness2` no está disponible: no hay binario, no está en PyPI (`404`) y el único
     `harness2.yaml` del sistema es un plugin de Hermes, no la CLI que espera el orquestador.
   Los `uv tool install` globales fallaron por el montaje de solo lectura de `~/.cache` y
   `~/.local`; se usaron directorios aislados dentro del workspace.
4. `DEEPSEEK_API_KEY` no estaba en el entorno. Se exportó al proceso del benchmark; no se
   persistió ni se versionó. La API acepta `deepseek-chat`; LiteLLM resuelve
   `deepseek/deepseek-chat`.
5. El comando solicitado con `--model` **no es válido** para el CLI real:

```text
orchestrate_ab_suite.py: error: unrecognized arguments: --model deepseek/deepseek-chat
```

`--timeout` sí se acepta como abreviatura de `--timeout-seconds`; `--harness2-bin` tampoco
existe en `main()`.

## 3. Ejecuciones y resultados oficiales

### 3.1 Orquestador sin adaptadores (ejecución RAW)

Las plantillas por defecto invocan:

- `freehand --goal <goal> --workspace <workspace>` (FreeHand 0.1.5 usa `-p <task>`);
- `mini-swe-agent --task <goal> --repo <workspace>` (mini-swe-agent 2.4.6 no tiene `--repo`).

| Brazo | Estado | AN-02 | AN-03 | AN-04 | AN-05 | Tiempo (s) | Notas |
|---|---|---|---|---|---|---:|---|
| `arnes7` | `EXECUTED` | `PASS` | `PASS` | `PASS` | `PASS` | 0.565 | CORE ACCEPTED via harness7.cli |
| `freehand` | `NO_OUTPUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.081 | Proceso terminó (rc=2) sin generar bouncing_ball.html |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.000 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `NO_OUTPUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.337 | Proceso terminó (rc=2) sin generar bouncing_ball.html |

### 3.2 Orquestador oficial + adaptadores CLI + DeepSeek (240 s)

Para mantener el repositorio sin cambios se añadieron dos shims fuera de git que solo traducen
la superficie CLI, registran logs y pasan el modelo DeepSeek:

- FreeHand: `-p <goal> --provider openai-chat --api-base https://api.deepseek.com/v1
  --model deepseek-chat --api-key-env DEEPSEEK_API_KEY`;
- mini-swe-agent: `--task <goal> --model deepseek/deepseek-chat --yolo --exit-immediately`,
  con `MSWEA_CONFIGURED=true` para evitar el onboarding interactivo.

Tabla oficial de `COMPARATIVA_FINAL.md`:

| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | AN-04 (1280x720) | AN-05 (390x844) | Tiempo (s) | Notas |
|---|---|---|---|---|---|---:|---|
| `arnes7` | `EXECUTED` | `PASS` | `PASS` | `PASS` | `PASS` | 0.566 | CORE ACCEPTED via harness7.cli |
| `freehand` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 240.007 | Timeout tras 240.0s |
| `harness2` | `SKIPPED_NOT_INSTALLED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 0.001 | Binario externo 'harness2' no instalado en PATH |
| `mini-swe-agent` | `TIMEOUT` | `SKIPPED` | `SKIPPED` | `SKIPPED` | `SKIPPED` | 240.091 | Timeout tras 240.0s |

Los dos brazos externos generaron su HTML antes del timeout. La función
`_run_external_arm` devuelve `("TIMEOUT", None, ...)` y descarta la ruta del candidato; por eso
quedaron en `SKIPPED`. El campo «Tiempo» mide solo la generación del brazo, no la evaluación
de los oráculos.

## 4. Evaluación post-hoc de los candidatos

Se reutilizó `evaluate_arm_html` con el mismo `SceneSpec` y los mismos oráculos
AN-02..AN-05 sobre los HTML que quedaron en `workspaces/<brazo>/bouncing_ball.html`. Esto no
modifica el informe oficial.

| Brazo | Estado | AN-02 | AN-03 | AN-04 | AN-05 |
|---|---|---|---|---|---|
| `freehand` | `TIMEOUT_ARTIFACT_EVALUATED` | `PASS` | `PASS` | `PASS` | `PASS` |
| `mini-swe-agent` | `TIMEOUT_ARTIFACT_EVALUATED` | `NO_EVIDENCE` | `FAIL` | `FAIL` | `FAIL` |

Detalle de la evaluación post-hoc:

- **FreeHand:** AN-02 `PASS` (11 impactos, error máximo de energía 0.000130, reposo
  alcanzado); AN-03 `PASS` sin hallazgos; AN-04/05 `PASS` en 1280x720 y 390x844, con 0
  errores de consola/CSP, controles `play/pause/reset` verificados y
  `state_progression_verified=true`.
- **mini-swe-agent:** AN-02 `NO_EVIDENCE` («No se encontró la trayectoria SAMPLES en el HTML»);
  AN-03 `FAIL` por `Script externo no permitido en bundle offline: './three.min.js'` y
  `URL externa detectada en script #1`; AN-04/05 `FAIL` con 0 errores de consola/CSP,
  controles verificados y `state_progression_verified=false`.

### 4.1 Diagnóstico por brazo

#### A — `arnes7`

- `_run_arnes7_arm` llama a `render_threejs_html(scene)` y al CLI de Arnés; **no usa DeepSeek**.
  Es un generador determinista del propio Arnés, no un agente comparable.
- HTML de 649 990 bytes, dos scripts inline (Three.js + app) con hashes SHA-256 en CSP
  estricta; sin `src` externos, `eval`, `new Function` ni manejadores `on*`.
- `const SAMPLES` con 721 muestras; 11 impactos, error máximo 0.000130, `min_y >= 0` y
  estado final en reposo.
- AN-04/05: 0 errores de consola/CSP, controles y avance verificados en ambos viewports.
- Incluye Three.js inline en lugar de cargar `./three.min.js` como archivo.

#### B — `freehand` (`freehand-ai 0.1.5`)

- HTML de 681 304 bytes, CSP estricta, 721 muestras; AN-02 con 11 impactos, error máximo
  0.000130 y reposo; AN-03 sin hallazgos; AN-04/05 `PASS`.
- **Fuga de oráculos:** su log muestra que salió del workspace y leyó
  `plugins/animation/oracles.py`, `plugins/animation/physics.py`,
  `evals/benchmarks/orchestrate_ab_suite.py` y el HTML de referencia del brazo `arnes7`.
  El propio log dice «We now know exact oracle. Need pass all» y «Reference simple UI. We can
  make much nicer while satisfying». Su resultado, por tanto, no es independiente: conoce los
  campos ocultos `SAMPLES`, `frameIndex`, `t_s` y `playing`.
- Superó el límite de 240 s; fue abortado cuando ya había escrito el candidato.

#### C — `harness2`

- No instalable: sin binario, sin paquete en PyPI y sin la CLI esperada. Estado
  `SKIPPED_NOT_INSTALLED`; no evaluado.

#### D — `mini-swe-agent 2.4.6`

- HTML de 28 268 bytes, CSP estricta, controles correctos y telemetría en
  `window.__HARNESS_SCENE_STATE__`.
- AN-02 `NO_EVIDENCE`: falta `const SAMPLES`; el enunciado no la menciona.
- AN-03 `FAIL`: usa `<script src="./three.min.js">`. El escáner rechaza cualquier `script src`,
  incluso el archivo local que el propio enunciado pide. Además, su regex de URL externa
  (`https?://|//`) marca los 20 comentarios `//` del script inline como si fueran URLs. No hay
  URL externa real ni `eval`/`on*`.
- AN-04/05 `FAIL`: el render es correcto (captura real, 0 errores de consola/CSP,
  `controls_verified=["play","pause","reset"]`), pero la telemetría usa `playback`, `running`,
  `time_s` y `frames`, mientras el oráculo exige `frameIndex`, `t_s` y `playing`
  (`plugins/animation/oracles.py`, líneas 218-223). Es un fallo de contrato oculto, no de
  renderizado.
- Agotó el timeout mientras seguía iterando sobre la física (umbrales de reposo y paradoja
  de Zeno); su HTML es un snapshot, no necesariamente la versión final.

### 4.2 Tasas de éxito y tiempos

| Lectura | A (`arnes7`) | B (`freehand`) | C (`harness2`) | D (`mini-swe-agent`) |
|---|---|---|---|---|
| Tabla oficial (240 s) | 4/4 `PASS` | 0/4, `TIMEOUT` 240.007 s | 0/4, `SKIPPED` 0.001 s | 0/4, `TIMEOUT` 240.091 s |
| Artefacto post-hoc | — | 4/4 `PASS` | no evaluable | 0/4 (`NO_EVIDENCE`/`FAIL`) |
| Ejecución RAW sin shims | 4/4 `PASS` | `NO_OUTPUT` en 0.081 s | `SKIPPED` | `NO_OUTPUT` en 0.337 s |

La suite oficial acredita **1 de 4 brazos (25 %)** con todos los criterios en `PASS`. El
proceso devolvió exit code 0 aunque los brazos externos fallaran, porque `main()` solo
comprueba `arnes7`.

## 5. `unshare --net --map-root-user` en este kernel

**Sí, funciona correctamente:**

```text
unshare --net --map-root-user true                  → exit 0
unshare --net --map-root-user bash -c 'id -u'       → 0
... ip -o link show                                 → solo lo, estado DOWN
... /dev/tcp/1.1.1.1/80                             → "La red es inaccesible"
unshare --net true                                  → EPERM (requiere --map-root-user)
```

`kernel.unprivileged_userns_clone=1`, `user.max_user_namespaces=2147483647`. El
`ExecutionSupervisor` del repositorio construye exactamente
`unshare --net --map-root-user ...`, pero el CLI del benchmark lo invoca con
`require_network_namespace=False` y los brazos externos usan `subprocess.run` directo: **la
suite A/B/C/D no quedó aislada de red**.

## 6. Defectos abiertos del testbed

1. **CLI incompatible:** `DEFAULT_EXTERNAL_COMMANDS` en
   `evals/benchmarks/orchestrate_ab_suite.py` no coincide con FreeHand 0.1.5 ni con
   mini-swe-agent 2.4.6. Sin shims, ambos terminan `NO_OUTPUT`.
2. **Modelo común no cableado:** `main()` solo acepta `--output-dir` y `--timeout-seconds`; no
   existe `--model` ni `--harness2-bin`. DeepSeek solo se aplicó con variables de entorno y shims.
   El brazo A no usa modelo.
3. **Contratos ocultos:** el enunciado no especifica `const SAMPLES` (AN-02) ni las claves
   exactas `frameIndex`, `t_s`, `playing` (AN-04/05). Un candidato correcto puede fallar solo
   por nomenclatura.
4. **AN-03 contradice el enunciado:** el objetivo pide usar `./three.min.js` local y el escáner
   rechaza cualquier `script src`; además confunde comentarios `//` con URLs externas.
5. **Timeout destructivo:** al agotar 240 s se descarta la ruta del HTML ya escrito y no se
   evalúa; el código de salida no refleja los fallos de los brazos externos.
6. **Sin aislamiento de oráculos:** los workspaces son subdirectorios del repositorio; FreeHand
   pudo leer los oráculos y el HTML de referencia. Los brazos externos tampoco se ejecutan bajo
   `unshare --net`.
7. **Métrica incompleta:** la tabla mide generación, no evaluación; las rutas reales son
   `workspaces/<brazo>/bouncing_ball.html`, no `<brazo>/bouncing_ball.html`.

## 7. Acciones recomendadas

1. Copiar cada brazo a un directorio temporal fuera del repositorio, con solo el enunciado y
   `three.min.js`, y ejecutarlo bajo `unshare --net --map-root-user` (o un contenedor
   equivalente).
2. Incluir en el enunciado el contrato completo de AN-02 y AN-04/05 (`SAMPLES` y claves de
   telemetría), o aceptar telemetría semánticamente equivalente.
3. Decidir explícitamente si Three.js debe ir inline o cargarse como `./three.min.js` local y
   alinear el escáner AN-03; corregir el falso positivo de `//`.
4. Actualizar las plantillas CLI a las versiones instaladas, exponer `--model` y evaluar el HTML
   aunque el proceso alcance el timeout.
5. Hacer que el código de salida falle si algún brazo no acredita sus criterios.
6. Publicar o indicar la fuente de `harness2`; mientras no exista, dejarlo fuera del diseño o
   marcarlo como no evaluable.

## 8. Evidencia de la ejecución

Los artefactos completos de esta ejecución quedaron en la máquina de ejecución, sin versionar:

- `evals/ab_runs/deepseek_cachyos_exp_01/COMPARATIVA_FINAL.md`;
- `evals/ab_runs/deepseek_cachyos_exp_01/benchmark_report.json`;
- `evals/ab_runs/deepseek_cachyos_exp_01/posthoc_report.json` y `posthoc_COMPARATIVA.md`;
- `evals/ab_runs/deepseek_cachyos_exp_01/logs/`;
- `evals/ab_runs/deepseek_cachyos_exp_01/screenshots/` (capturas reales de Playwright);
- `evals/ab_runs/deepseek_cachyos_exp_01/workspaces/<brazo>/bouncing_ball.html`;
- `evals/ab_runs/deepseek_cachyos_exp_01_official_raw/` (ejecución RAW sin adaptadores).

Este documento resume las tablas, hallazgos y límites observados en esa ejecución.
