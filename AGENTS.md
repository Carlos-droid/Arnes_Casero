# Reglas de ingeniería — Arnés 7.1.5

1. El agente propone; el controlador autoriza; el supervisor de ejecución registra; el verificador T08 acredita; el agregador decide; la puerta de promoción aplica.
2. Ninguna llamada solicitada equivale a una acción ejecutada ni a un efecto verificado.
3. Toda evidencia, informe y aprobación pertenece a una revisión, un `run_id`, un `attempt_id` y un `candidate_seq` concretos.
4. Una nota, un plugin, una skill o una puntuación nunca levantan un bloqueo crítico ni modifican `TrustPolicy` o `AcceptanceCatalog`.
5. Todo fallo corregido deja un caso de regresión ejecutable; solo una laguna de política añade una regla.
6. Una instrucción en texto no cuenta como control sin prueba negativa verificada por T08.
7. `PLAN` no escribe en el repositorio ni en el recurso; el estado operativo se persiste en bases SQLite fuera del espacio editable.
8. Ningún proceso que ejecute código de herramientas tiene acceso a claves privadas Ed25519 ni a variables de entorno heredadas.
9. Código estricto: Python 3.11+, Pydantic v2, `mypy --strict`, `ruff`, `black` (88 cols) y `pytest` real sin mocks en pruebas de integración.
10. Ninguna salida estructural (`ACCEPTED_STRUCTURAL_ONLY`) sustituye la verificación semántica, física o visual del dominio.
