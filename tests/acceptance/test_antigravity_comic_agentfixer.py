from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from harness7.agentfixer import FailureDetection
from harness7.contracts import DataClass
from harness7.crypto import sha256_hex
from harness7.learning import LearningRegistry
from harness7.plugins import PluginError, PluginLoader
from harness7.runtime_env import RuntimeHost, detect_runtime_environment
from plugins.comic.fixer import FailureCategory, diagnose_comic_failures
from plugins.comic.oracles import (
    evaluate_cm01_scene_state,
    evaluate_cm02_plate_structure,
    evaluate_cm03_panels_integrity,
)
from plugins.comic.schema import ComicSceneState

REPO_ROOT = Path(__file__).resolve().parents[2]
COMIC_MANIFEST = REPO_ROOT / "plugins" / "comic" / "manifest.json"


def _write_minimal_png(path: Path, width: int, height: int) -> None:
    """Genera un PNG válido mínimo con encabezado IHDR exacto (sin mocks)."""
    sig = b"\x89PNG\r\n\x1a\n"

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    path.write_bytes(
        sig + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def test_runtime_detection_auto_antigravity_and_standalone(tmp_path: Path) -> None:
    # 1. Auto con señal de Antigravity (incluso con GEMINI_API_KEY presente)
    res_agy = detect_runtime_environment(
        mode="auto",
        environ={"ANTIGRAVITY_SESSION": "sess-1", "GEMINI_API_KEY": "secret-dummy"},
        cwd=tmp_path,
    )
    assert res_agy.host == RuntimeHost.ANTIGRAVITY_HOST
    assert res_agy.skip_direct_api is True
    assert res_agy.has_external_api_key is True
    assert "env:ANTIGRAVITY_SESSION" in res_agy.detected_signals

    # 2. Auto sin señales de Antigravity -> STANDALONE_API
    res_std = detect_runtime_environment(mode="auto", environ={}, cwd=tmp_path)
    assert res_std.host == RuntimeHost.STANDALONE_API
    assert res_std.skip_direct_api is False
    assert res_std.has_external_api_key is False

    # 3. Override explícito a antigravity y a api
    assert (
        detect_runtime_environment(
            mode="antigravity", environ={}, cwd=tmp_path
        ).skip_direct_api
        is True
    )
    assert (
        detect_runtime_environment(
            mode="api", environ={"ANTIGRAVITY_SESSION": "sess-1"}, cwd=tmp_path
        ).skip_direct_api
        is False
    )


def test_comic_plugin_manifest_loads_with_sha256_pin() -> None:
    expected_sha = sha256_hex(COMIC_MANIFEST.read_bytes())
    loader = PluginLoader(pinned_manifest_hashes={"comic": expected_sha})
    loaded = loader.load(COMIC_MANIFEST, expected_data_class=DataClass.PUBLIC)
    assert loaded.manifest.plugin_id == "comic"
    assert ("comic.assemble", "1.0.0") in loaded.tool_specs
    assert ("comic.validate", "1.0.0") in loaded.tool_specs
    assert loaded.manifest.can_modify_trust_policy is False
    assert loaded.manifest.can_modify_acceptance_catalog is False

    # Prueba negativa: SHA-256 alterado bloqueado
    bad_loader = PluginLoader(pinned_manifest_hashes={"comic": "0" * 64})
    with pytest.raises(PluginError, match="SHA-256 de manifiesto alterado"):
        bad_loader.load(COMIC_MANIFEST)


def test_comic_oracles_and_agentfixer_learning_loop(tmp_path: Path) -> None:
    scene = ComicSceneState(
        page_num=2,
        scene_id="E01",
        grid="2+2+2",
        text_free=True,
        spatial_anchors={
            "window": "left",
            "amber_armchair": "left",
            "blue_sofa": "center_back",
        },
        prop_cardinalities={"europe_map": 1, "red_suitcase": 1},
        outfit_locks={"hugo": "brown_hair+black_glasses"},
    )
    assert evaluate_cm01_scene_state(scene).passed is True

    # Lámina válida (sin <text> y 2079x3142)
    svg_ok = tmp_path / "P02.svg"
    svg_ok.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>',
        encoding="utf-8",
    )
    png_ok = tmp_path / "P02.png"
    _write_minimal_png(png_ok, 2079, 3142)
    assert (
        evaluate_cm02_plate_structure(
            svg_path=svg_ok, png_path=png_ok, scene=scene
        ).passed
        is True
    )

    # Prueba negativa: <text> en lámina text_free + dimensión incorrecta
    svg_bad = tmp_path / "P02_bad.svg"
    svg_bad.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><text>HOLA</text></svg>',
        encoding="utf-8",
    )
    png_bad = tmp_path / "P02_bad.png"
    _write_minimal_png(png_bad, 1024, 1024)
    cm02_fail = evaluate_cm02_plate_structure(
        svg_path=svg_bad, png_path=png_bad, scene=scene
    )
    assert cm02_fail.passed is False
    assert {d.category for d in cm02_fail.detections} == {
        FailureCategory.TEXT_LEAK,
        FailureCategory.DIMENSION_MISMATCH,
    }

    # CM-03: 6 viñetas válidas JPEG
    panels: list[Path] = []
    for i in range(1, 7):
        p = tmp_path / f"P02-V0{i}.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
        panels.append(p)
    assert (
        evaluate_cm03_panels_integrity(
            panel_paths=panels, expected_count=6, page_num=2
        ).passed
        is True
    )

    # AgentFixer + LearningRegistry (L-01)
    registry = LearningRegistry(
        db_path=tmp_path / "learning.sqlite",
        regressions_dir=tmp_path / "regressions",
    )
    extra_visual = FailureDetection(
        detector_id="vlm.room_mirror",
        category=FailureCategory.ROOM_MIRROR,
        severity="MAJOR",
        subject_id="P02-V01",
        evidence="Sillón ámbar apareció a la derecha en lugar de izquierda",
        rule_based=False,
    )
    report = diagnose_comic_failures(
        run_id="run-comic-p02",
        detections=[*cm02_fail.detections, extra_visual],
        learning_registry=registry,
    )
    assert len(report.diagnoses) == 3
    assert len(report.recommendations) == 3
    assert all(rec.advisory_only is True for rec in report.recommendations)
    assert len(report.recorded_incident_ids) == 3
