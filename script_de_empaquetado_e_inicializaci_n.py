"""
Script de despliegue inicial de Arnés 7.1.5 para Antigravity.
Crea la estructura de directorios, pyproject.toml, AGENTS.md,
y los módulos principales del núcleo listos para ejecutar pytest y mypy --strict.

Uso:
    python3 bootstrap_arnes7.py --target ./arnes7_repo
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

DIRECTORIES = [
    "docs",
    "policy",
    "schemas",
    "acceptance",
    "scripts",
    "src/harness7/canonical",
    "src/harness7/oracles",
    "src/harness7/adapters",
    "plugins/animation/renderers",
    "plugins/animation/assets",
    "evals/fixtures/files-json",
    "evals/fixtures/sqlite-row",
    "evals/fixtures/animation",
    "evals/golden/sqlite-row-1",
    "evals/regressions",
    "tests/unit",
    "tests/contracts",
    "tests/integration",
    "tests/security",
    "tests/visual",
    "tests/acceptance",
]

INIT_FILES = [
    "src/harness7/__init__.py",
    "src/harness7/canonical/__init__.py",
    "src/harness7/oracles/__init__.py",
    "src/harness7/adapters/__init__.py",
    "plugins/__init__.py",
    "plugins/animation/__init__.py",
    "plugins/animation/renderers/__init__.py",
]

PYPROJECT_TOML = """[build-system]
requires = ["setuptools>=69", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "arnes7"
version = "7.1.5"
description = "Controlador determinista y agnóstico de ejecución verificable para agentes"
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.7,<3.0",
    "jsonschema>=4.22,<5.0",
    "cryptography>=42.0,<45.0",
    "PyYAML>=6.0,<7.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.2,<9.0",
    "ruff>=0.5,<1.0",
    "black>=24.4,<26.0",
    "mypy>=1.10,<2.0",
    "types-PyYAML>=6.0,<7.0",
]
visual = [
    "playwright>=1.45,<2.0",
    "Pillow>=10.3,<12.0",
]

[tool.setuptools.packages.find]
where = ["src", "plugins"]

[tool.black]
line-length = 88
target-version = ["py311"]

[tool.ruff]
line-length = 88
target-version = "py311"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "SIM"]

[tool.mypy]
python_version = "3.11"
strict = true
warn_return_any = true
warn_unused_configs = true
mypy_path = ["src", "plugins"]
"""

AGENTS_MD = """# Reglas de ingeniería — Arnés 7.1.5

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
"""

PROMPT_ANTIGRAVITY = """# Instrucciones de trabajo para Antigravity (Arnés 7.1.5)

1. Lee `docs/SPEC_ARNES_7_1_5.md` y `AGENTS.md` antes de modificar código.
2. Verifica que todos los archivos del núcleo (`crypto.py`, `contracts.py`, `canonical/`, `store.py`, `acceptance.py`, `policy.py`, `supervisor.py`, `worker.py`, `recovery.py`, `controller.py`, `oracles/g02.py`, `verifier.py`, `aggregator.py`, `promotion.py`) estén colocados en `src/harness7/`.
3. Ejecuta `python scripts/gen_schemas.py` para materializar los 15 JSON Schema 2020-12 en `schemas/`.
4. Ejecuta la puerta de calidad obligatoria:
   - `ruff check src plugins tests scripts`
   - `black --check --line-length 88 src plugins tests scripts`
   - `mypy --strict src plugins tests scripts`
   - `pytest -q`
5. Solo cuando CORE esté en verde (`V-01..V-14`, `A-01..A-04`, `PG-01..PG-05`), implementa el plugin `plugins/animation/` (Three.js empaquetado localmente sin CDN + Playwright móvil `390x844`).
"""


def build_workspace(target: Path, init_git: bool = True) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for rel_dir in DIRECTORIES:
        (target / rel_dir).mkdir(parents=True, exist_ok=True)

    for rel_init in INIT_FILES:
        init_path = target / rel_init
        if not init_path.exists():
            init_path.write_text('"""Arnés 7.1.5 package."""\n', encoding="utf-8")

    (target / "pyproject.toml").write_text(PYPROJECT_TOML, encoding="utf-8")
    (target / "AGENTS.md").write_text(AGENTS_MD, encoding="utf-8")
    (target / "docs" / "ANTIGRAVITY_HANDOFF.md").write_text(
        PROMPT_ANTIGRAVITY, encoding="utf-8"
    )

    if init_git and not (target / ".git").exists():
        subprocess.run(["git", "init"], cwd=target, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Inicializa el repositorio Arnés 7.1.5")
    parser.add_argument("--target", type=Path, default=Path("./arnes7"))
    parser.add_argument("--no-git", action="store_true")
    args = parser.parse_args()

    build_workspace(args.target, init_git=not args.no_git)
    print(f"Estructura creada en: {args.target.resolve()}")
    print("Siguiente paso: copia los archivos .py generados en sus rutas correspondientes y ejecuta pytest.")


if __name__ == "__main__":
    main()