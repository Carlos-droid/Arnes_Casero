# ADR-001: Generalización de `VisualObservation.renderer`

- **Fecha:** 2026-12-23
- **Estado:** Aceptado (Fase A Pre-R0 — Arnés 7.1.5)
- **Ámbito contractual:** `src/harness7/contracts.py` (`VisualObservation`, `schema_version = "1.0.0"`) y `schemas/visualobservation-1.0.0.schema.json`
- **Referencia de auditoría:** G5 (Compatibilidad contractual — G5-C01)

## Contexto

En el commit base `8adf667`, el contrato `VisualObservation` del núcleo restringía el campo `renderer` al tipo literal `Literal["canvas2d", "threejs"]`. Esto introducía un acoplamiento directo entre el núcleo agnóstico (`src/harness7/`) y el plugin de demostración `plugins/animation/`, impidiendo que otros plugins (por ejemplo `plugins/comic` u otros renderizadores futuros) emitieran `VisualObservation` sin modificar el núcleo.

## Decisión

Se generaliza `VisualObservation.renderer` a una cadena no vacía validada por patrón identificador seguro:

```python
renderer: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
```

Cada plugin declara y valida su propio catálogo cerrado de renderizadores en su capa de dominio.

## Compatibilidad retroactiva (G5)

- **Retrocompatible con artefactos existentes:** Los valores previos `"canvas2d"` y `"threejs"` cumplen íntegramente `^[a-z0-9][a-z0-9._-]{0,63}$` y siguen siendo válidos sin migración de datos ni coerción silenciosa.
- **Rechazo estricto de valores inválidos:** Cadenas vacías, espacios, mayúsculas no normalizadas, caracteres de control o rutas (`../`, `/`) son rechazadas por Pydantic v2 y por el JSON Schema regenerado (`schemas/visualobservation-1.0.0.schema.json`).
- **Rollback:** En caso de reversión, restaurar el literal `Literal["canvas2d", "threejs"]` y regenerar `schemas/` mediante `uv run python scripts/gen_schemas.py` devuelve el contrato exactamente a su estado anterior para despliegues que solo usen `animation`.
