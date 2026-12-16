# Benchmark Comparativo A/B/C/D en Linux CachyOS

Guía de despliegue y ejecución completa de los 4 brazos (`arnes7`, `freehand`, `harness2`, `mini-swe-agent`) sobre **Linux CachyOS** (Arch-based) con aislamiento real de red (`unshare --net`) y verificación física/seguridad/visual compartida.

---

## 1. Requisitos del Sistema (CachyOS / Arch Linux)

Instala las dependencias base del sistema y utilidades de namespaces (`util-linux` provee `unshare`):

```bash
sudo pacman -Syu --needed \
  git python uv util-linux sqlite \
  nss nspr atk at-spi2-core cups libdrm libxkbcommon \
  libxcomposite libxdamage libxfixes libxrandr mesa pango cairo alsa-lib
```

Comprueba que los user/network namespaces están habilitados para `ExecutionSupervisor`:

```bash
unshare --net --map-root-user ip link
```

---

## 2. Preparación de Arnés 7.1.5 y Playwright Chromium

```bash
uv sync --extra dev --extra visual
uv run playwright install chromium
uv run python scripts/gen_schemas.py
```

Verifica la puerta de calidad antes de lanzar la comparativa:

```bash
uv run ruff check src plugins tests scripts evals
uv run black --check --line-length 88 src plugins tests scripts evals
uv run mypy --strict src plugins tests scripts evals
uv run pytest -q
```

---

## 3. Instalación de los Brazos Externos (`freehand`, `harness2`, `mini-swe-agent`)

Instala las herramientas CLI externas en entornos aislados con `uv tool install`:

```bash
# FreeHand
uv tool install freehand

# mini-SWE-agent
uv tool install mini-swe-agent

# Harness 2 (si se dispone de paquete o repositorio local)
uv tool install ./ruta/a/harness2
```

> [!NOTE]
> Si alguno de los binarios externos no está presente en `PATH`, `orchestrate_ab_suite.py` registra el brazo limpiamente como `SKIPPED_NOT_INSTALLED` sin interrumpir el resto de la suite.

---

## 4. Ejecución de la Suite Comparativa A/B/C/D

```bash
PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers \
uv run python -m evals.benchmarks.orchestrate_ab_suite \
  --output-dir evals/benchmarks/out_cachyos \
  --timeout-seconds 240 \
  --model deepseek/deepseek-chat \
  --api-base https://api.deepseek.com/v1 \
  --arnes7-mode live
```

Opciones adicionales del orquestador v2:
- `--arnes7-mode scripted|live`: ejecuta `arnes7` en modo determinista (`scripted`) o generando con el mismo LLM remoto (`live`).
- `--strict-exit`: devuelve código de salida `1` si cualquier brazo ejecutado no acredita los 4 criterios (`AN-02..AN-05`).
- Los workspaces se crean automáticamente en `/tmp/arnes7_bench_*` **fuera del repositorio** para evitar fuga de oráculos.
- Si un brazo alcanza `--timeout-seconds` habiendo escrito `bouncing_ball.html`, se registra como `TIMEOUT_PARTIAL` y su artefacto se evalúa igualmente.

### Artefactos generados
- `evals/benchmarks/out_cachyos/benchmark_report.json`: resultados estructurados por brazo (`AN-02`, `AN-03`, `AN-04`, `AN-05`, tiempos y hallazgos).
- `evals/benchmarks/out_cachyos/COMPARATIVA_FINAL.md`: tabla comparativa lista para revisión.
- `evals/benchmarks/out_cachyos/screenshots/<brazo>/`: capturas PNG reales de Playwright en escritorio (`1280x720`) y móvil (`390x844`) con WebGL por software (`--use-gl=angle --use-angle=swiftshader`).
- `evals/benchmarks/out_cachyos/artifacts/`: `VisualObservation` firmadas con Ed25519 en `ArtifactStore`.
