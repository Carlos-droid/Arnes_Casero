# Arnés 7 — Especificación Técnica de Limpieza de Núcleo y Auditoría M1 (v1.8 Consolidada)

- **Fecha:** 2026-12-23
- **Propósito:** Documento maestro reconciliado tras las dos auditorías sobre el repositorio real (commit `8adf667`, Arnés 7.1.5, 53 passed en árbol limpio). Define:
  - **Fase A (Pre-R0):** Corrección obligatoria de las 5 fugas de dominio y cableado detectadas en `src/harness7/` antes de congelar el baseline.
  - **Fase B (Paquete M1):** Materialización del paquete de auditoría independiente (puertas G1–G5, revisión G6, checklist R0–R9, registros de defectos/correcciones/regresiones y suite adversarial G4).
- **Estado de auditoría:** `INSUFFICIENT` (preparación documental; no se han ejecutado todavía G1–G5 ni la revisión independiente G6). Ninguna plantilla ni ejemplo sintético constituye evidencia de `PASS`.

---

## 1. Reconciliación con el Repositorio Real (`8adf667`, Arnés 7.1.5)

El material de origen combina un marco de auditoría M1 heredado (v0.4.0, 34 tests) con el estado real de `Arnes_7_1` (v7.1.5, commit `8adf667`, 53 passed). Reglas de alineación vinculantes:

- **Sin fabricación de evidencia:** Los 53 tests locales de desarrollo (`pytest -q`, `mypy --strict`, `ruff`, `black`) son control de desarrollo local, no aceptación independiente de G1–G6.
- **Núcleo estrictamente agnóstico:** `src/harness7/` no puede importar `plugins.*` ni incrustar conceptos de dominio (`animation`, `bouncing_ball.html`, `comic`, `viñeta`, `AN-*`, `CM-*`). `plugins/animation` y `plugins/comic` son extensiones/demos desacopladas cargadas vía `PluginLoader`.
- **Orden estricto Pre-R0 -> R0:** Primero se ejecuta la Fase A para eliminar las fugas de dominio del núcleo (`8adf667`) y dejar `pytest` limpio. Solo tras commitear la Fase A y la materialización de `audit/m1/` (Fase B) se congela R0. A partir de R0, cualquier cambio al núcleo exige trazabilidad `M1-DEF-NNNN -> M1-FIX-NNNN -> M1-REG-NNNN`.
- **Alineación de controles heredados (v0.4.0 -> 7.1.5):**
  - En **G4**, los antiguos "ciclos DAG" se mapean a los controles reales del controlador (`PolicyEngine`, transiciones inválidas de fase `PLAN -> BUILD -> VERIFY`, bloqueo por `POLICY_LOOP`/`STUCK`, allowlist de herramientas y rechazo de `$ref` externos en JSON Schema).
  - En **G5**, la compatibilidad contractual se evalúa sobre los esquemas reales versionados en `schemas/` (`schema_version` `"1.0.0"` / `"2.0.0"`), incluyendo cualquier cambio de contrato introducido en Fase A (como la generalización de `VisualObservation.renderer`) documentado mediante ADR.

---

## 2. Fase A (Pre-R0): Correcciones Obligatorias de Desacoplamiento en `8adf667`

Antes de congelar el baseline R0, corregir los 5 defectos reales identificados en el commit `8adf667`:

| ID | Archivo afectado | Defecto observado en `8adf667` | Corrección exigida |
|---|---|---|---|
| **PRE-01** | `src/harness7/live_agent.py` | Importa `plugins.animation` y hardcodea `bouncing_ball.html`, `renderer="threejs"`, `SceneSpec` y criterios `AN-*`. | Mover `LiveAnimationRunner` a `plugins/animation/live_runner.py` (o extraer en `src/harness7/live_agent.py` un runner genérico agnóstico que reciba adaptadores/oráculos inyectados por el plugin, con cero imports de `plugins.*`). Actualizar imports en `evals/benchmarks/orchestrate_ab_suite.py`, `cli.py` y tests. |
| **PRE-02** | `src/harness7/agentfixer.py` | Mezcla el motor genérico *Detección -> Causa -> Recomendación* con taxonomía de cómic (`BORDER_LEAK`, `TEXT_LEAK`, `PALETTE_DRIFT`, `ROOM_MIRROR`, `OUTFIT_DRIFT`, `ANATOMY_ERROR`, 17x26 cm, `CM-03`). | Mantener en `src/harness7/agentfixer.py` únicamente el motor genérico parametrizable (taxonomía/reglas inyectables). Mover el catálogo, categorías, prompts y criterio por defecto `CM-03` a `plugins/comic/fixer.py`. |
| **PRE-03** | `src/harness7/contracts.py` | `VisualObservation.renderer` está acoplado al literal `canvas2d\|threejs`. | Cambiar `VisualObservation.renderer` a `str` no vacío (`min_length=1`, patrón identificador seguro) para que cada plugin declare y valide sus propios renderers. Regenerar esquemas con `scripts/gen_schemas.py` y documentar la compatibilidad retroactiva (`canvas2d` y `threejs` siguen siendo válidos) en un ADR breve para G5. |
| **PRE-04** | `src/harness7/cli.py` | `--runtime antigravity` calcula `skip_direct_api`, pero solo lo imprime; no se propaga a `run_task_spec` ni al runner live. | Propagar `skip_direct_api: bool` a `run_task_spec` y al runner live para que, cuando sea `True`, suprima efectivamente cualquier invocación HTTP directa a APIs de LLM (fallando cerrado o delegando según el modo) y añadir test de regresión que verifique 0 llamadas salientes. |
| **PRE-05** | `pyproject.toml` | `evals/ab_runs/` está excluido de `ruff`/`black`/`mypy`, pero no de `pytest`, provocando recolección de `test_page.py` generados en corridas previas. | Añadir `[tool.pytest.ini_options]` con `norecursedirs = [".git", ".venv", "evals/ab_runs", "evals/audit_runs", ".playwright-browsers"]`. |

**Blindaje arquitectónico obligatorio:** Crear `tests/architecture/test_core_is_domain_agnostic.py` que inspeccione vía `ast` todos los archivos `.py` bajo `src/harness7/` y falle si existe cualquier import de `plugins` o referencia hardcodeada a dominios demo (`bouncing_ball`, `BORDER_LEAK`, `PALETTE_DRIFT`, `CM-03`, `AN-02`).

---

## 3. Reglas de Auditoría (`audit/m1/REVIEW_RULES.md`)

- **PASS estricto:** Exige evidencia verificable, `sha256`, `baseline_sha`, identidad del productor/operador, fecha UTC (`YYYY-MM-DDTHH:MM:SSZ`), comando ejecutado y `exit_code`.
- **Semántica de veredictos:**
  - `PASS`: cumplimiento demostrado con evidencia independiente y reproducible.
  - `FAIL`: incumplimiento demostrado.
  - `INSUFFICIENT`: falta evidencia o artefacto obligatorio.
  - `NOT_EVALUATED`: criterio o puerta aún no revisados.
- **Ciclo de vida de defectos (append-only):**
  - `NEW -> TRIAGED -> IN_PROGRESS -> FIXED_PENDING_RETEST -> VERIFIED -> CLOSED` (o `REOPENED` si falla el retest).
  - Prohibido sobrescribir registros; cada transición se añade a `history` con `actor`, `utc` y `note`.
- **Regla de bloqueo:** Cualquier defecto `CRITICAL` o `HIGH` abierto bloquea `ACCEPTED`. Todo fix requiere causa raíz, commit y diff, prueba específica del fallo y regresión total sobre el mismo commit.
- **Invalidación por cambio de baseline:** Si cambia `baseline_sha`, deben repetirse todas las pruebas dependientes de ese baseline; nunca se reutilizan logs anteriores.
- **Separación de roles:** El Revisor debe ser distinto del Autor, y el Aprobador confirma G1–G6. La salida del generador/agente no cuenta como evidencia independiente.
- **Plantillas no acreditan:** Ninguna plantilla con campos `null` o ejemplos con `"synthetic_example": true` declara completada una puerta.

---

## 4. Matriz de Puertas de Evidencia (G1–G5) y Revisión Independiente (G6)

| Puerta | Objetivo | Artefactos Exigidos (`Gx-E01..E0N`) | Criterios Exactos (`Gx-C01..C0N`) | Regla de PASS |
|---|---|---|---|---|
| **G1** | Regresión histórica | `original_v0_1_source`, `original_v0_1_tests`, `original_sha256`, `original_execution_log`, `adapted_execution_log`, `case_comparison`, `approved_exception_or_diff` | `G1-C01`: Baseline histórico íntegro identificado<br>`G1-C02`: Casos originales ejecutados o excepción aprobada<br>`G1-C03`: Comportamientos equivalentes y desviaciones documentadas<br>`G1-C04`: No se modifica código histórico para fabricar PASS | Equivalencia demostrada o excepción formal firmada; cero alteraciones al código histórico. |
| **G2** | Instalación reproducible | `python_platform`, `requirements_hash_locked`, `wheelhouse_manifest`, `offline_install_log`, `sbom`, `clean_test_log` | `G2-C01`: Todas las dependencias directas y transitivas con hashes (`uv export --format requirements-txt --locked`)<br>`G2-C02`: Instalación `--no-index --require-hashes` sin red<br>`G2-C03`: Instalación y suite exit 0 en entorno limpio<br>`G2-C04`: Wheelhouse autorizado y SBOM archivado | Instalación offline reproducible desde `requirements.lock` derivado de `uv.lock` y suite exit 0. |
| **G3** | CI independiente | `pipeline_definition`, `runner_identity`, `commit_sha`, `ci_job_log`, `junit_xml`, `artifact_hashes` | `G3-C01`: Runner independiente del autor<br>`G3-C02`: CI ejecuta commit congelado<br>`G3-C03`: Suite y controles obligatorios PASS<br>`G3-C04`: Artefactos y logs verificables | Runner externo sobre `commit_sha` congelado con JUnit XML y checksums conservados. |
| **G4** | Pruebas adversariales | `corpus_manifest`, `boundary_logs`, `no_side_effect_log`, `remote_ref_block_log`, `fuzz_log`, `negative_results` | `G4-C01`: Límites de bytes 65535/65536/65537 y profundidad 31/32/33<br>`G4-C02`: `NaN`, `Infinity`, claves duplicadas, tipos ajenos a JSON y Unicode controlados<br>`G4-C03`: Transiciones inválidas, `POLICY_LOOP`/`STUCK`, tool no autorizada y `$ref` externo rechazados<br>`G4-C04`: Sin efectos laterales no autorizados ni acceso remoto<br>`G4-C05`: Semillas, entorno y resultados reproducibles | Todo input inválido falla cerrado sin efectos laterales ni red; semillas reproducibles. |
| **G5** | Compatibilidad contractual | `old_schema`, `new_schema`, `schema_diff`, `compatibility_adr`, `legacy_fixtures`, `compatibility_tests`, `rollback_evidence` | `G5-C01`: Cambios contractuales (`schemas/` `"1.0.0"`/`"2.0.0"`, p. ej. `VisualObservation.renderer`) documentados en ADR<br>`G5-C02`: Versiones desconocidas rechazadas sin coerción silenciosa<br>`G5-C03`: Migración explícita o rechazo probado con fixtures legacy<br>`G5-C04`: Rollback o recuperación documentados y probados | Cero coerciones silenciosas; fixtures legacy y rollback verificados. |
| **G6** | Dictamen independiente | Evidencia completa G1–G5 + checklist R0–R9 + acta firmada | Cierre M1 | `ACCEPTED` solo si G1–G5 son `PASS`, 0 defectos `CRITICAL`/`HIGH` abiertos y único `baseline_sha`. |

---

## 5. Checklist Operativo de Auditoría (R0–R9)

| Paso | Título | Rol | Instrucciones | Salida Requerida | Criterio de Aceptación |
|---|---|---|---|---|---|
| **R0** | Congelar baseline | Autor | Crear commit/tag inmutable tras Fase A+B; calcular SHA-256 de `src/`, `schemas/`, `tests/`, `plugins/`, `policy/`, `pyproject.toml`, `AGENTS.md`; registrar UTC. | commit/tag, `R0_baseline.json`, `SHA256SUMS` | SHA y versión `7.1.5` presentes; sin cambios posteriores. |
| **R1** | Asignar independencia | Aprobador | Designar revisor distinto del autor; documentar conflictos, permisos y responsabilidad. | Declaración de independencia | Identidades y separación de roles acreditadas. |
| **R2** | Verificar custodia | Revisor | Descargar paquete en ubicación de solo lectura; recalcular SHA-256 y comparar cada artefacto. | Registro de comparación y cadena de custodia | Todos los hashes coinciden; discrepancias abren defecto. |
| **R3** | Reproducir instalación y tests | Revisor | Crear venv limpio, desactivar red, instalar wheelhouse con hashes, ejecutar suite y guardar logs. | pip log, JUnit XML, exit codes | G1 y G2 con evidencia reproducible. |
| **R4** | Inspección estática | Revisor | Comparar JSON Schema con validación runtime; revisar imports (núcleo agnóstico), `$ref` remotos, permisos, secretos y dependencias. | Informe de revisión estática | Sin hallazgos críticos/altos sin resolver. |
| **R5** | Pruebas adversariales | Revisor | Ejecutar corpus G4 (64 KiB, profundidad 32, `$ref` externos, fases/política, allowlist); medir efectos y registrar semillas. | Casos JSONL y logs | Todo inválido falla cerrado, sin efectos laterales. |
| **R6** | Trazabilidad y defectos | Revisor | Vincular criterio -> código -> test -> evidencia; abrir defectos con severidad y reproducción. | Matriz y `defects.jsonl` | Todos los criterios cubiertos o `INSUFFICIENT` explícito. |
| **R7** | Correcciones y retests | Autor y Revisor | Autor corrige en nuevo commit; revisor reproduce fallo antiguo, test específico nuevo y suite completa. | `fixes.jsonl`, `regressions.jsonl`, diff y logs | Cero regresiones y cero defectos altos/críticos abiertos. |
| **R8** | Dictamen | Revisor y Aprobador | Evaluar G1–G6 y firmar `ACCEPTED`, `REJECTED` o `INSUFFICIENT`, indicando exclusiones. | Acta y aprobación verificable | `ACCEPTED` solo si todas las puertas son `PASS`. |
| **R9** | Archivo | Custodio | Guardar `EvidenceBundle` de solo lectura con índice, hashes, acta, retests, retención y ruta de custodia. | Manifiesto final y ubicación | Acceso, integridad y retención confirmados. |

---

## 6. Estructura del Paquete de Auditoría (`audit/m1/`) y Contratos Exactos

```text
audit/m1/
├── README.md
├── REVIEW_RULES.md
├── SHA256SUMS.json          # Rutas POSIX relativas ordenadas sobre audit/m1/ (excluye SHA256SUMS.json)
├── templates/
│   ├── G1_template.json
│   ├── G2_template.json
│   ├── G3_template.json
│   ├── G4_template.json
│   └── G5_template.json
├── checklists/
│   ├── R0_R9_checklist.json
│   └── R0_R9_checklist.csv
└── examples/
    ├── defect_example.json
    ├── correction_example.json
    └── regression_example.json
```

- **Salidas de ejecución (`freeze-r0` y corridas de auditoría):** Se escriben fuera de `audit/m1/`, en `evals/audit_runs/<timestamp>/R0_baseline.json` (sin versionar), para no invalidar jamás `audit/m1/SHA256SUMS.json`.
- **Valores fijos de cabecera en `G1_template.json..G5_template.json`:**
  - `"project": "Arnes7"`, `"milestone": "M1"`, `"contract_version": "2.0.0"`, `"core_version": "7.1.5"`.
  - `"status": "NOT_EVALUATED"`, `"review": { "decision": "INSUFFICIENT", "reviewer_id": null, "approval_ref": null, "reviewed_utc": null }`.
  - Todos los elementos de `evidence` con `"result": "MISSING"` y campos de captura en `null`.
  - Todos los elementos de `criteria` con los `id` y `requirement` exactos de la Sección 4, `"expected": "PASS with independently verified evidence"`, `"actual": null`, `"status": "NOT_EVALUATED"`, `"evidence_ids": []`.
- **Ejemplos sintéticos (`examples/*.json`):** Todos llevan `"synthetic_example": true` y estados no ejecutados (`NEW`, `FIXED_PENDING_RETEST`, `NOT_EXECUTED` / `INSUFFICIENT`).

---

## 7. Prompt Exacto para Antigravity (Fase A + Fase B)

```text
Lee `docs/SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md` y `AGENTS.md` y ejecuta las Fases A y B en orden estricto sobre el estado actual (`8adf667`, Arnés 7.1.5):

### FASE A — Limpieza de Núcleo Agnóstico (Pre-R0)
1. **Desacoplar `live_agent.py` (PRE-01):**
   - Elimina cualquier import de `plugins.animation` y cualquier hardcodeo de `bouncing_ball.html`, `SceneSpec`, `renderer="threejs"` o criterios `AN-*` dentro de `src/harness7/live_agent.py`.
   - Mueve `LiveAnimationRunner` a `plugins/animation/live_runner.py` (dejando en `src/harness7/live_agent.py`, si aplica, solo interfaces/utilidades genéricas agnósticas de dominio) y actualiza los imports en `evals/benchmarks/orchestrate_ab_suite.py`, `src/harness7/cli.py` y `tests/`.
2. **Desacoplar `agentfixer.py` (PRE-02):**
   - Mantén en `src/harness7/agentfixer.py` únicamente el motor genérico *Detección -> Causa -> Recomendación* (aceptando catálogo/taxonomía inyectados).
   - Mueve la taxonomía de cómic (`BORDER_LEAK`, `TEXT_LEAK`, `PALETTE_DRIFT`, `ROOM_MIRROR`, `OUTFIT_DRIFT`, `ANATOMY_ERROR`, 17x26 cm y `CM-03`) a `plugins/comic/fixer.py` y actualiza sus imports y tests.
3. **Generalizar `VisualObservation.renderer` (PRE-03):**
   - Cambia `VisualObservation.renderer` en `src/harness7/contracts.py` de literal acoplado (`canvas2d|threejs`) a `str` no vacío (`min_length=1`, patrón identificador seguro) para que cada plugin valide sus propios renderers.
   - Regenera `schemas/` con `uv run python scripts/gen_schemas.py` y crea un ADR conciso en `docs/adr/ADR-001-visual-observation-renderer-generico.md` documentando la retrocompatibilidad para G5.
4. **Cablear `--runtime antigravity` (PRE-04):**
   - Propaga `skip_direct_api: bool` desde `src/harness7/cli.py` hasta `run_task_spec` y el runner live para que suprima efectivamente cualquier llamada HTTP directa a APIs externas cuando sea `True`. Añade un test real verificando 0 llamadas HTTP salientes con `--runtime antigravity`.
5. **Proteger `pytest` en `pyproject.toml` (PRE-05):**
   - Configura `[tool.pytest.ini_options]` con `norecursedirs = [".git", ".venv", "evals/ab_runs", "evals/audit_runs", ".playwright-browsers"]`.
6. **Guardia arquitectónica automática:**
   - Crea `tests/architecture/test_core_is_domain_agnostic.py` usando `ast` para asegurar que ningún archivo bajo `src/harness7/` importa `plugins` ni contiene identificadores de dominio demo (`bouncing_ball`, `BORDER_LEAK`, `PALETTE_DRIFT`, `CM-03`, `AN-02`).

### FASE B — Paquete de Auditoría M1 (`audit/m1/`) y Suite Adversarial G4
1. **Materializar `audit/m1/`:**
   - Crea `README.md`, `REVIEW_RULES.md`, `templates/G1_template.json`..`G5_template.json` (con `core_version: "7.1.5"`, `contract_version: "2.0.0"` y los criterios exactos `G1-C01..G5-C04` de la Sección 4 en estado `NOT_EVALUATED`/`MISSING`/`INSUFFICIENT`), `checklists/R0_R9_checklist.json`, `checklists/R0_R9_checklist.csv` y `examples/{defect,correction,regression}_example.json` con `"synthetic_example": true`.
2. **Herramienta determinista `scripts/audit_m1_tools.py`:**
   - Subcomando `checksums`: genera/verifica (`--verify`) `audit/m1/SHA256SUMS.json` con rutas POSIX relativas ordenadas sobre `audit/m1/` (excluyendo `SHA256SUMS.json`).
   - Subcomando `freeze-r0`: genera `evals/audit_runs/<timestamp>/R0_baseline.json` (fuera de `audit/m1/`) con `commit_sha`, `core_version`, fecha UTC e inventario SHA-256 de `src/`, `schemas/`, `tests/`, `plugins/`, `policy/`, `pyproject.toml` y `AGENTS.md`.
3. **Suite adversarial real G4 (`tests/security/test_g4_adversarial_boundaries.py`):**
   - Sin mocks: pruebas exactas de fronteras de payload (`65535`, `65536`, `65537` bytes), profundidad JSON (`31`, `32`, `33`), rechazo de `NaN`/`Infinity`/claves duplicadas/Unicode problemático, rechazo de `$ref` externos sin tráfico de red y sin efectos laterales, y rechazo de transiciones de fase/`POLICY_LOOP`/`STUCK` y tools no autorizadas con semillas fijas reproducibles.
4. **Tests de integridad del paquete (`tests/contracts/test_audit_m1_package.py`):**
   - Valida parseo estricto de `G1..G5` y `R0_R9_checklist.json`, ausencia total de `PASS` pre-rellenados, `"synthetic_example": true` en todos los ejemplos y coincidencia al 100 % con `audit/m1/SHA256SUMS.json`.
5. **Documentación y puerta de calidad:**
   - Enlaza `docs/SPEC_AUDITORIA_M1_V1_8_ANTIGRAVITY.md` desde `docs/README.md` y actualiza `docs/CHANGELOG.md`.
   - Ejecuta y deja 100 % en verde:
     `uv run ruff check src plugins tests scripts evals && uv run black --check --line-length 88 src plugins tests scripts evals && uv run mypy --strict src plugins tests scripts evals && uv run pytest -q`
```
