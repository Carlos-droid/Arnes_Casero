# Plugin `hermes_dory` (`HERMES-DORY-01` / `DORY-PILOT-01`)

Plugin desacoplado de dominio sobre **Arnés 7.1.5** sin modificaciones al núcleo (`src/harness7/`).

- **Ontología cerrada:** [ontology.json](ontology.json) (3 criterios `HD-01..HD-03`, 8 categorías de fallo, 6 eventos de telemetría `PILOT_*`, patrones de secreto y archivos prohibidos en `work_dir`).
- **Manifiesto:** [manifest.json](manifest.json) (`can_modify_trust_policy: false`, `can_modify_acceptance_catalog: false`; SHA-256 calculado en runtime vía `PluginLoader`).
- **Nivel de aceptación actual:** `advisory_structural` (no acreditado por T08 hasta completar HD-T12).

## Ejecución empírica reproducible (E-HD-1..E-HD-4)

```powershell
.venv\Scripts\python.exe scripts/run_dory_pilot_empirical.py
```

Genera `empirical_report.json` y trazas `telemetry.jsonl` / `run_summary.json` fuera del espacio editable en `evals/audit_runs/<UTC>/hermes_dory/`.

