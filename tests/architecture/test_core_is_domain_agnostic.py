from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_SRC_DIR = REPO_ROOT / "src" / "harness7"

FORBIDDEN_DEMO_IDENTIFIERS: tuple[str, ...] = (
    "bouncing_ball",
    "BORDER_LEAK",
    "PALETTE_DRIFT",
    "CM-03",
    "AN-02",
)


def _iter_core_python_files() -> list[Path]:
    return sorted(CORE_SRC_DIR.rglob("*.py"))


def test_core_has_zero_plugin_imports() -> None:
    """
    Guardia arquitectónica Pre-R0: ningún módulo bajo src/harness7/ puede
    importar `plugins` ni `plugins.*`.
    """
    violations: list[str] = []
    for py_file in _iter_core_python_files():
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "plugins" or alias.name.startswith("plugins."):
                        violations.append(f"{rel}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "plugins" or mod.startswith("plugins."):
                    violations.append(f"{rel}:{node.lineno} from {mod} import ...")

    assert not violations, (
        "El núcleo src/harness7/ debe ser estrictamente agnóstico de plugins:\n"
        + "\n".join(violations)
    )


def test_core_has_no_hardcoded_demo_domain_identifiers() -> None:
    """
    Guardia arquitectónica Pre-R0: ningún archivo de src/harness7/ puede
    contener referencias hardcodeadas a dominios de demostración.
    """
    violations: list[str] = []
    for py_file in _iter_core_python_files():
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for token in FORBIDDEN_DEMO_IDENTIFIERS:
                    if token in node.value:
                        violations.append(
                            f"{rel}:{node.lineno} constante contiene '{token}'"
                        )
            elif isinstance(node, ast.Name):
                for token in FORBIDDEN_DEMO_IDENTIFIERS:
                    if token in node.id:
                        violations.append(
                            f"{rel}:{node.lineno} identificador contiene '{token}'"
                        )

    assert not violations, (
        "Se detectaron identificadores de dominios demo dentro de src/harness7/:\n"
        + "\n".join(violations)
    )
