# Walkthrough — Sesión 2026-12-25 (`FrontierPackage`, M1, `exp05-live` 4/4 y `hermes_dory`)

- **Fecha:** 2026-12-25
- **Rama actual:** `feat/hermes-dory-plugin` (commit `f8f54ac`)
- **Estado:** Verificado en local (`104 passed in 57.82s`, `mypy --strict` en 86 archivos, `audit/m1/SHA256SUMS.json` al 100 %)

## 1. Hitos completados hoy

| Commit | Cambio | Verificación principal |
|---|---|---|
| `cd8279d` | `FrontierPackage v1` (`schemas/frontierpackage-1.0.0.schema.json`, 23 esquemas), validador estricto (`frontier.py`), observabilidad fuera del workspace (`telemetry.py`), vertical CORE E2E (`vertical_core.py`), flags CLI `--frontier-package` / `--telemetry-dir`, `REG-001..REG-004` y `generate_m1_evidence.py`. | `86 passed`, empíricas **E1–E4** `all_pass: true`. |
| `e357297` | Contrato físico `AN-02` reforzado en `plugins/animation/live_runner.py` (`vy_mps` + fallback `vy_m_s`), `test_an02_feedback.py`, nota **G1**, checker **G2** (`verify_g2_offline.py`) y workflow CI **G3** (`.github/workflows/m1-ci.yml`). | `G2`: 14/14 paquetes con `--offline --require-hashes` (`G2 OFFLINE OK`). `G3`: GitHub Actions `m1-verify` verde en `1m 17s` (run `51821653150`). |
| `6f75b6a` | Script `scripts/prepare_g4_g5_records.py` con verificación legacy y rollback para **G4/G5**. | `G4`/`G5`: `DRAFT_LOCAL_PASS`, `audit/m1/SHA256SUMS.json` intacto (100 %). |
| `00e9c8f` | Merge de PR #1 (`feat/frontier-package-observability-m1` → `master`). | Integrado en `origin/master`. |
| `0e3cb2c` | Benchmark `exp05-live` en CachyOS con DeepSeek. | **`arnes7`: 4/4 PASS en `20.102 s`, `attempts=1`, `returns=0`, `passed=True`**. |
| `f8f54ac` | Plugin desacoplado `plugins/hermes_dory/` (`HD-T01..HD-T11`), `ontology.json` (3 criterios `HD-01..HD-03`, 8 categorías disjuntas, 6 eventos `PILOT_*`), `REG-005`/`REG-006` y `scripts/run_dory_pilot_empirical.py`. | **`104 passed in 57.82s`**, núcleo `src/harness7/` intacto (0 cambios), `E-HD-1..E-HD-4` `all_pass: true` (`acceptance_level="advisory_structural"`). |

## 2. Estado de la Auditoría M1 (`INSUFFICIENT` hasta firmas)

- **G1:** `INSUFFICIENT` — borrador listo para firma en `evals/audit_runs/m1_closure_pack/G1_exception_draft.md`.
- **G2:** Verificado local offline (14/14 paquetes con hashes SHA-256 en `venv_g2_offline`).
- **G3:** `PASS` en CI independiente (`ubuntu-latest`, run `51821653150`, `1m 17s`).
- **G4 / G5:** `DRAFT_LOCAL_PASS` en `evals/audit_runs/20261225T172315Z/m1_draft/`.
- **G6:** Pendiente de revisión/firma independiente (`evals/audit_runs/m1_closure_pack/G6_signoff_draft.md`) y archivo del ZIP `m1-g3-evidence-...`.

## 3. Pendientes opcionales / siguientes pasos

1. Firmar **G1** y **G6** y archivar el ZIP `m1-g3-evidence-...` para cerrar M1 como `ACCEPTED`.
2. **HD-T12:** integrar `plugins/hermes_dory/` con T08 (`SemanticVerifier` + `CampaignAggregator`).
3. **HD-T13:** sustituir `build_reference_output` por los requisitos reales de negocio de `HERMES-DORY-01` / `DORY-PILOT-01`.
4. Benchmark comparativo **35B / 12B / 9B**.
