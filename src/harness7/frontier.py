from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.exceptions import Unresolvable

from harness7.contracts import FrontierPackage, IngestionLimits
from harness7.crypto import (
    CryptoError,
    canonical_json_bytes,
    sha256_hex,
    strict_json_loads,
)


class FrontierValidationError(ValueError):
    """Error cerrado al validar un FrontierPackage."""


@dataclass(frozen=True)
class ValidatedFrontierPackage:
    package: FrontierPackage
    package_sha256: str
    raw_bytes_len: int


def _check_depth(obj: Any, max_depth: int, current: int = 1) -> None:
    if current > max_depth:
        raise FrontierValidationError(
            f"Profundidad JSON excede el límite permitido ({max_depth})"
        )
    if isinstance(obj, dict):
        for v in obj.values():
            _check_depth(v, max_depth, current + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_depth(item, max_depth, current + 1)


def _reject_remote_refs(obj: Any) -> None:
    if isinstance(obj, dict):
        ref = obj.get("$ref")
        if isinstance(ref, str) and (
            ref.startswith("http://")
            or ref.startswith("https://")
            or ref.startswith("file://")
        ):
            raise FrontierValidationError(f"Referencia externa prohibida: {ref}")
        for v in obj.values():
            _reject_remote_refs(v)
    elif isinstance(obj, list):
        for item in obj:
            _reject_remote_refs(item)


def load_frontier_schema(schema_path: Path | None = None) -> dict[str, Any]:
    path = (
        schema_path
        if schema_path is not None
        else Path(__file__).resolve().parents[2]
        / "schemas"
        / "frontierpackage-1.0.0.schema.json"
    )
    if not path.is_file():
        raise FrontierValidationError(f"Esquema no encontrado: {path}")
    return dict(json.loads(path.read_text(encoding="utf-8")))


def validate_frontier_package_bytes(
    raw_bytes: bytes,
    *,
    limits: IngestionLimits | None = None,
    schema_path: Path | None = None,
) -> ValidatedFrontierPackage:
    lim = limits or IngestionLimits(
        max_bundle_bytes=65536, max_json_depth=32, max_array_items=10_000
    )
    if len(raw_bytes) > lim.max_bundle_bytes:
        raise FrontierValidationError(
            f"Tamaño ({len(raw_bytes)} bytes) excede max_bundle_bytes "
            f"({lim.max_bundle_bytes})"
        )
    try:
        parsed = strict_json_loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, CryptoError, ValueError) as exc:
        raise FrontierValidationError(f"JSON inválido o no estricto: {exc}") from exc

    if not isinstance(parsed, dict):
        raise FrontierValidationError("FrontierPackage raíz debe ser un objeto JSON")

    _check_depth(parsed, lim.max_json_depth)
    _reject_remote_refs(parsed)

    version = parsed.get("schema_version")
    if version != "1.0.0":
        raise FrontierValidationError(
            f"schema_version no soportada: {version!r} (esperado '1.0.0')"
        )

    schema = load_frontier_schema(schema_path)
    validator = Draft202012Validator(schema, registry=Registry())
    try:
        errors = sorted(validator.iter_errors(parsed), key=lambda e: list(e.path))
    except Unresolvable as exc:
        raise FrontierValidationError(
            f"Referencia no resoluble bloqueada: {exc}"
        ) from exc
    if errors:
        first = errors[0]
        location = "/".join(str(p) for p in first.path) or "<root>"
        raise FrontierValidationError(
            f"Violación JSON Schema en {location}: {first.message}"
        )

    try:
        pkg = FrontierPackage.model_validate(parsed)
    except Exception as exc:
        raise FrontierValidationError(f"Validación Pydantic fallida: {exc}") from exc

    canon = canonical_json_bytes(json.loads(pkg.model_dump_json()))
    return ValidatedFrontierPackage(
        package=pkg,
        package_sha256=sha256_hex(canon),
        raw_bytes_len=len(raw_bytes),
    )


def validate_frontier_package_file(
    package_path: Path,
    *,
    limits: IngestionLimits | None = None,
    schema_path: Path | None = None,
) -> ValidatedFrontierPackage:
    if not package_path.is_file():
        raise FrontierValidationError(f"Archivo no encontrado: {package_path}")
    return validate_frontier_package_bytes(
        package_path.read_bytes(), limits=limits, schema_path=schema_path
    )
