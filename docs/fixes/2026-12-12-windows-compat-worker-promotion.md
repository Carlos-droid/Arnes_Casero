# Fix: Compatibilidad Windows en fsync de directorios y límites de subproceso

- **Fecha:** 2026-12-12
- **Criterio / Regla:** Compatibilidad multiplataforma (`worker.py`, `supervisor.py`, `promotion.py`)
- **Validación:** `tests/acceptance/test_aggregator_pg.py::test_promotion_gate_pg01_to_pg05` y `uv run mypy --strict`

## Síntoma y Causa Raíz
1. En Windows, `os.open(str(dir_path), os.O_RDONLY)` lanza `PermissionError` al intentar abrir un directorio para `os.fsync`, haciendo fallar `PromotionGate.apply_file_promotion` (`PG-01..PG-05`).
2. `mypy --strict` en Windows reportaba errores `[attr-defined]` sobre `resource.setrlimit` en `worker.py` y `os.killpg` / `signal.SIGKILL` en `supervisor.py` por ser APIs POSIX.

## Solución
- Se protegieron con `if sys.platform != "win32":` las llamadas a `os.fsync(dir_fd)` en [promotion.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/promotion.py) y [worker.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/worker.py), la importación de `resource` en `worker.py`, y `os.killpg` con fallback `proc.kill()` en [supervisor.py](file:///c:/Users/carlo/Documents/Proyectos_Phyton/Arnes_7_1/src/harness7/supervisor.py).

## Verificación
- `uv run mypy --strict src plugins tests scripts`: 0 errores.
- `uv run pytest -q`: 36 passed.
