# Reglas de Auditoría Independiente M1 (`REVIEW_RULES`)

1. **PASS estricto:** Exige evidencia verificable con `sha256`, `baseline_sha`, identidad del productor/operador (`producer_id`), fecha UTC (`YYYY-MM-DDTHH:MM:SSZ`), comando ejecutado (`command`) y `exit_code`.
2. **Semántica de veredictos:**
   - `PASS`: cumplimiento demostrado con evidencia independiente y reproducible.
   - `FAIL`: incumplimiento demostrado.
   - `INSUFFICIENT`: falta evidencia o artefacto obligatorio.
   - `NOT_EVALUATED`: criterio o puerta aún no revisados.
3. **Ciclo de vida de defectos (append-only):**
   - `NEW -> TRIAGED -> IN_PROGRESS -> FIXED_PENDING_RETEST -> VERIFIED -> CLOSED` (o `REOPENED` si falla el retest).
   - Prohibido sobrescribir registros; cada transición se añade a `history` con `actor`, `utc` y `note`.
4. **Regla de bloqueo:** Cualquier defecto `CRITICAL` o `HIGH` abierto bloquea `ACCEPTED`. Todo fix requiere causa raíz, commit y diff, prueba específica del fallo y regresión total sobre el mismo commit.
5. **Invalidación por cambio de baseline:** Si cambia `baseline_sha`, deben repetirse todas las pruebas dependientes de ese baseline; nunca se reutilizan logs anteriores.
6. **Separación de roles:** El Revisor debe ser distinto del Autor, y el Aprobador confirma G1–G6. La salida del generador/agente no cuenta como evidencia independiente.
7. **Plantillas y ejemplos no acreditan:** Ninguna plantilla con campos `null` o ejemplos con `"synthetic_example": true` declara completada una puerta.
