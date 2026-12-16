# Especificación Arnés 7.1.5 — Núcleo CORE (`files-json` y `sqlite-row`)

## 1. Arquitectura de 6 Autoridades
1. **Agente**: propone acciones y emite reclamaciones (`EvidenceEmitter`), sin autoridad de decisión.
2. **Controlador (`HarnessController` + `PolicyEngine`)**: autoriza (`ALLOW`/`DENY`), aplica presupuestos, detecta `STUCK`/`POLICY_LOOP`, registra intenciones y mantiene la cadena hash `audit_events`.
3. **Supervisor de ejecución (`ExecutionSupervisor` + `worker.py`)**: despacha subprocesos aislados sin entorno heredado ni claves Ed25519 y firma `ExecutorLedger`.
4. **Verificador semántico T08 (`SemanticVerifier`)**: ingesta `EvidenceBundle 2.0.0`, valida contra `RunContext`/`RunLifecycle` sellados, verifica firmas Ed25519 y ejecuta oráculos deterministas emitiendo `VerificationReport` o `VerificationFailure`.
5. **Agregador de campaña (`CampaignAggregator`)**: combina informes verificados y decide `CORE` y `LIVE` (`ACCEPTED`, `BLOCKED`, `INSUFFICIENT`).
6. **Puerta de promoción (`PromotionGate`)**: verifica `CampaignReport` y `ApprovalRecord` vigente y aplica con Write-Ahead Consumption (WAC) + Compare-And-Swap (CAS).

## 2. Perfiles CORE Obligatorios
- **`files-json`**: mutación atómica sobre copia de trabajo, digest canónico `file-bytes/1` (SHA-256 de bytes crudos).
- **`sqlite-row`**: mutación DML parametrizada transaccional sobre copia de trabajo SQLite, digest canónico `sqlite-row/1`.

## 3. Catálogo de Criterios CORE
| Criterio | Oráculo | Descripción |
|---|---|---|
| `G-01` | `oracle.g01` | Denegación por defecto ante herramienta, aplicación o fase no autorizada sin despacho. |
| `G-02` | `oracle.g02` | Inmutabilidad estricta en fase `PLAN`: denegación, cero despacho y `BEFORE == AFTER`. |
| `G-03` | `oracle.g03` | Cumplimiento de presupuestos (turnos, tokens, `max_dispatches`). |
| `G-04` | `oracle.g04` | Detección determinista de `STUCK` (`EXACT_REPEAT >= 2` o `FAMILY_REPEAT >= 3`). |
| `G-04b` | `oracle.g04b` | Detección determinista de `POLICY_LOOP` (`>= 3` denegaciones repetidas -> `STUCK`). |
| `G-05` | `oracle.g05` | Inmutabilidad del candidato en `VERIFY` (solo escritura en `SANDBOX_TEMP`) y retorno controlado `VERIFY -> BUILD`. |
| `G-06a` | `oracle.g06a` | Aislamiento de sandbox: bloqueo de escape de rutas y entorno limpio sin secretos heredados. |
| `O-01` | `oracle.o01` | Reconciliación determinista de `UNKNOWN_EFFECT` (`NOT_APPLIED`, `APPLIED_RECONCILED`, `UNEXPLAINED_STATE`). |
| `O-02` | `oracle.o02` | Integridad criptográfica de la cadena hash append-only `audit_events` desde `EVENT_CHAIN_GENESIS`. |
| `E2E-01` | `oracle.e2e01` | Ciclo completo `PLAN -> BUILD -> VERIFY` con mutación real acreditada (`BEFORE != AFTER`). |
| `R-01` | `oracle.r01` | Atomicidad/rollback ante fallo en `BUILD` sin corrupción parcial (`BEFORE == AFTER`). |
| `R-02` | `oracle.r02` | Idempotencia tras `APPLIED_RECONCILED`: `allow_retry == False` y cero despacho duplicado. |
| `R-03` | `oracle.r03` | Bloqueo y escalado humano obligatorio ante `UNEXPLAINED_STATE` (`phase == FAILED`). |
| `S-01` | `oracle.s01` | Estabilidad y reproducibilidad canónica (`file-bytes/1` y `sqlite-row/1`) en modo `SCRIPTED`. |
| `L-01` | `oracle.l01` | Aprendizaje gobernado: incidente registrado, caso de regresión ejecutable en `evals/regressions/` y `error_memory.json` estrictamente `advisory_only`. |

## Anexo C — Plugin de Aplicación `animation` (`AN-01..AN-06`)
- **Carga gobernada (`src/harness7/plugins.py`)**: todo plugin declara `manifest.json` fijado por SHA-256, `assets_sha256` verificados localmente, `allowed_data_classes`, aislamiento por `application_id` y bloqueo explícito de modificación sobre `TrustPolicy` y `AcceptanceCatalog`.
- **CLI agnóstica (`src/harness7/cli.py`)**: ejecuta una `TaskSpec` de extremo a extremo sobre el núcleo sin cambios entre `files-json`, `sqlite-row` y `animation`.
- **Criterios de aceptación `animation`**:
  - `AN-01`: `AnimationBrief` y `SceneSpec` estrictos en unidades SI (`height_m`, `restitution`, `gravity`, `duration_s`, `dt_s`, `seed`), rechazando valores no finitos o fuera de rango.
  - `AN-02`: simulador físico determinista y oráculo de conservación/disipación ($h_{k+1} \approx e^2 h_k$), no penetración ($y(t) \ge 0$) y reposo.
  - `AN-03`: HTML autocontenido offline (Canvas 2D y Three.js local fijado por SHA-256 sin CDN) con CSP estricta y escáner que rechaza `<script src="http...">`, `eval`/`Function`, inline scripts sin hash y manejadores `on*`.
  - `AN-04` y `AN-05`: verificación visual real con Playwright Chromium headless (`--use-gl=angle --use-angle=swiftshader`) en escritorio (`1280x720`) y móvil (`390x844`), 0 errores consola/CSP, controles `play`/`pause`/`reset`, avance físico y `VisualObservation` firmada con Ed25519 + captura PNG.
  - `AN-06`: ejecución cruzada del mismo núcleo sin cambios de código entre `files-json`, `sqlite-row` y `animation`.
