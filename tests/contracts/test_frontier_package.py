from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness7.contracts import IngestionLimits, TaskSpec
from harness7.frontier import (
    FrontierValidationError,
    validate_frontier_package_bytes,
    validate_frontier_package_file,
)


def _valid_package_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "package_id": "pkg-vertical-001",
        "goal": "Actualizar JSON de configuracion y verificar T08",
        "constraints": ["no-external-network", "no-secrets"],
        "acceptance_criteria": ["E2E-01", "O-02", "S-01"],
        "budget": {
            "max_attempts": 3,
            "max_tool_calls": 16,
            "timeout_seconds": 60,
        },
        "provenance": {
            "producer_id": "antigravity-frontier",
            "model_name": "gemini-frontier",
            "created_at": "2026-12-25T12:00:00Z",
            "source_commit": "75ed903",
        },
        "task_spec": {
            "schema_version": "1.0.0",
            "campaign_id": "camp-fp-01",
            "run_id": "run-fp-01",
            "task_id": "task-fp-01",
            "trace_id": "trace-fp-01",
            "application_id": "app-core",
            "profile_id": "files-json",
            "environment": "ci-local",
            "data_class": "internal",
            "mode": "SCRIPTED",
            "target_resource": "config.json",
            "payload": {"target_value": "ok"},
        },
    }


def _padded_json_bytes(exact_size: int) -> bytes:
    base = _valid_package_dict()
    base["goal"] = ""
    raw = json.dumps(base, separators=(",", ":")).encode("utf-8")
    pad_len = exact_size - len(raw)
    assert pad_len >= 1
    base["goal"] = "a" * pad_len
    out = json.dumps(base, separators=(",", ":")).encode("utf-8")
    assert len(out) == exact_size
    return out


def _nested_payload(depth: int) -> dict[str, Any]:
    # Estructura raíz (1) -> task_spec (2) -> payload (3) -> nodos anidados
    node: dict[str, Any] = {"leaf": True}
    for _ in range(depth - 4):
        node = {"n": node}
    base = _valid_package_dict()
    base["task_spec"]["payload"] = node
    return base


def test_frontier_package_valid_and_taskspec_backward_compatible(
    tmp_path: Path,
) -> None:
    raw = _valid_package_dict()
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(json.dumps(raw), encoding="utf-8")

    validated = validate_frontier_package_file(pkg_path)
    assert validated.package.package_id == "pkg-vertical-001"
    assert len(validated.package_sha256) == 64

    # Retrocompatibilidad G5: TaskSpec embebido sigue validando con taskspec-1.0.0
    parsed_task = TaskSpec.model_validate(raw["task_spec"])
    assert parsed_task.run_id == validated.package.task_spec.run_id


@pytest.mark.parametrize(
    "size,should_pass", [(65535, True), (65536, True), (65537, False)]
)
def test_frontier_package_byte_boundaries(size: int, should_pass: bool) -> None:
    # goal tiene max_length=4000, así que usamos limits bajos proporcionales para
    # no chocar con max_length o rellenamos constraints en caso de 65536.
    if size <= 4000:
        data = _padded_json_bytes(size)
        lim = IngestionLimits(
            max_bundle_bytes=size, max_json_depth=32, max_array_items=10_000
        )
        res = validate_frontier_package_bytes(data, limits=lim)
        assert res.raw_bytes_len == size
        return

    base = _valid_package_dict()
    base["constraints"] = []
    # Cada item "x" * 100 ocupa ~103 bytes con comillas/coma
    base_bytes = len(json.dumps(base, separators=(",", ":")).encode("utf-8"))
    chunk = "c" * 1000
    while len(json.dumps(base, separators=(",", ":")).encode("utf-8")) < size - 1020:
        base["constraints"].append(chunk)
    cur_len = len(json.dumps(base, separators=(",", ":")).encode("utf-8"))
    rem = size - cur_len - 3  # ',""'
    if cur_len == base_bytes:
        rem = size - cur_len - 2  # '""'
    base["constraints"].append("p" * rem)
    raw = json.dumps(base, separators=(",", ":")).encode("utf-8")
    assert len(raw) == size

    lim = IngestionLimits(
        max_bundle_bytes=65536, max_json_depth=32, max_array_items=10_000
    )
    if should_pass:
        res = validate_frontier_package_bytes(raw, limits=lim)
        assert res.raw_bytes_len == size
    else:
        with pytest.raises(FrontierValidationError, match="max_bundle_bytes"):
            validate_frontier_package_bytes(raw, limits=lim)


@pytest.mark.parametrize("depth,should_pass", [(31, True), (32, True), (33, False)])
def test_frontier_package_depth_boundaries(depth: int, should_pass: bool) -> None:
    raw = json.dumps(_nested_payload(depth)).encode("utf-8")
    if should_pass:
        res = validate_frontier_package_bytes(raw)
        assert res.package.package_id == "pkg-vertical-001"
    else:
        with pytest.raises(FrontierValidationError, match="Profundidad JSON"):
            validate_frontier_package_bytes(raw)


@pytest.mark.parametrize(
    "bad_ref",
    [
        "https://evil.example/schema.json",
        "http://127.0.0.1:8080/ref.json",
        "file:///etc/passwd",
    ],
)
def test_frontier_package_rejects_remote_ref(bad_ref: str) -> None:
    base = _valid_package_dict()
    base["task_spec"]["payload"] = {"$ref": bad_ref}
    raw = json.dumps(base).encode("utf-8")
    with pytest.raises(FrontierValidationError, match="Referencia externa"):
        validate_frontier_package_bytes(raw)


def test_frontier_package_rejects_unknown_version_and_non_strict_json() -> None:
    bad_ver = _valid_package_dict()
    bad_ver["schema_version"] = "2.0.0"
    with pytest.raises(FrontierValidationError, match="schema_version no soportada"):
        validate_frontier_package_bytes(json.dumps(bad_ver).encode("utf-8"))

    # NaN prohibido
    raw_nan = json.dumps(_valid_package_dict()).replace('"ok"', "NaN").encode("utf-8")
    with pytest.raises(FrontierValidationError, match="JSON inválido"):
        validate_frontier_package_bytes(raw_nan)

    # Claves duplicadas prohibidas
    raw_dup = b'{"schema_version":"1.0.0","schema_version":"1.0.0","package_id":"p"}'
    with pytest.raises(FrontierValidationError, match="JSON inválido"):
        validate_frontier_package_bytes(raw_dup)

    # Campo desconocido prohibido (additionalProperties: false vía StrictModel)
    extra = _valid_package_dict()
    extra["unexpected_field"] = 123
    with pytest.raises(FrontierValidationError, match="Violación JSON Schema"):
        validate_frontier_package_bytes(json.dumps(extra).encode("utf-8"))
