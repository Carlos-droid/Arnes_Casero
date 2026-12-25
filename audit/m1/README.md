# Paquete de Auditoría Independiente M1 — Arnés 7.1.5

- **Proyecto:** Arnes7 (`core_version: 7.1.5`, `contract_version: 2.0.0`)
- **Hito:** M1 (Puertas G1–G5 y Dictamen Independiente G6)
- **Estado actual:** `INSUFFICIENT` (paquete preparado; ninguna puerta G1–G6 ha sido ejecutada ni acreditada todavía).

## Estructura del paquete

```text
audit/m1/
├── README.md
├── REVIEW_RULES.md
├── SHA256SUMS.json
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

## Herramientas deterministas

- Verificar integridad de `audit/m1/`:
  `uv run python scripts/audit_m1_tools.py checksums --verify`
- Congelar baseline R0 (escribe fuera de `audit/m1/`, en `evals/audit_runs/<timestamp>/R0_baseline.json`):
  `uv run python scripts/audit_m1_tools.py freeze-r0`

> **Importante:** Ninguna plantilla con campos `null`/`MISSING` ni los ejemplos en `examples/` (`"synthetic_example": true`) constituyen evidencia de `PASS`.
