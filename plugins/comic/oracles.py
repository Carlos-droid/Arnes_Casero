from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from pathlib import Path

from harness7.agentfixer import FailureDetection
from harness7.contracts import StrictModel
from plugins.comic.fixer import FailureCategory
from plugins.comic.schema import ComicSceneState


class ComicOracleResult(StrictModel):
    """Resultado determinista de un oráculo del plugin `comic`."""

    criterion_id: str
    passed: bool
    reason: str
    detections: tuple[FailureDetection, ...] = ()


def read_png_dimensions(png_path: Path) -> tuple[int, int]:
    """Lee ancho y alto directamente del encabezado IHDR de un PNG."""
    raw = png_path.read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Archivo PNG inválido: {png_path}")
    w, h = struct.unpack(">II", raw[16:24])
    return int(w), int(h)


def evaluate_cm01_scene_state(scene: ComicSceneState) -> ComicOracleResult:
    """CM-01: Valida que el contrato de escena tenga anclas y cardinalidades válidas."""
    detections: list[FailureDetection] = []
    if not scene.spatial_anchors:
        detections.append(
            FailureDetection(
                detector_id="cm01.spatial_anchors",
                category=FailureCategory.ROOM_MIRROR,
                severity="MAJOR",
                subject_id=f"P{scene.page_num:02d}",
                evidence="spatial_anchors vacío: sin ancla espacial fija",
            )
        )
    for prop_name, count in scene.prop_cardinalities.items():
        if count < 0:
            detections.append(
                FailureDetection(
                    detector_id="cm01.prop_cardinality",
                    category=FailureCategory.PROP_DUPLICATION,
                    severity="MAJOR",
                    subject_id=f"P{scene.page_num:02d}:{prop_name}",
                    evidence=f"Cardinalidad inválida ({count}) para {prop_name}",
                )
            )
    if detections:
        return ComicOracleResult(
            criterion_id="CM-01",
            passed=False,
            reason="Contrato SceneState incompleto o inválido",
            detections=tuple(detections),
        )
    return ComicOracleResult(
        criterion_id="CM-01",
        passed=True,
        reason="SceneState válido con anclas espaciales y props declarados",
    )


def evaluate_cm02_plate_structure(
    *,
    svg_path: Path,
    png_path: Path,
    scene: ComicSceneState,
) -> ComicOracleResult:
    """
    CM-02: Verifica XML válido del SVG, ausencia de <text> si text_free=True,
    y dimensiones exactas en píxeles del PNG (2079x3142 a 300 DPI).
    """
    detections: list[FailureDetection] = []
    page_tag = f"P{scene.page_num:02d}"

    if not svg_path.is_file():
        detections.append(
            FailureDetection(
                detector_id="cm02.svg_exists",
                category=FailureCategory.SCHEMA_PARSE,
                severity="CRITICAL",
                subject_id=page_tag,
                evidence=f"SVG ausente: {svg_path}",
            )
        )
    else:
        svg_text = svg_path.read_text(encoding="utf-8")
        try:
            root = ET.fromstring(svg_text)
        except ET.ParseError as exc:
            detections.append(
                FailureDetection(
                    detector_id="cm02.svg_xml",
                    category=FailureCategory.SCHEMA_PARSE,
                    severity="CRITICAL",
                    subject_id=page_tag,
                    evidence=f"SVG malformado: {exc}",
                )
            )
        else:
            if scene.text_free:
                has_text = any(el.tag.lower().endswith("text") for el in root.iter())
                if has_text:
                    detections.append(
                        FailureDetection(
                            detector_id="cm02.text_free",
                            category=FailureCategory.TEXT_LEAK,
                            severity="CRITICAL",
                            subject_id=page_tag,
                            evidence="Elemento <text> detectado en lámina text_free",
                        )
                    )

    if not png_path.is_file():
        detections.append(
            FailureDetection(
                detector_id="cm02.png_exists",
                category=FailureCategory.DIMENSION_MISMATCH,
                severity="CRITICAL",
                subject_id=page_tag,
                evidence=f"PNG ausente: {png_path}",
            )
        )
    else:
        try:
            w, h = read_png_dimensions(png_path)
            if (w, h) != (scene.expected_px_width, scene.expected_px_height):
                detections.append(
                    FailureDetection(
                        detector_id="cm02.png_dims",
                        category=FailureCategory.DIMENSION_MISMATCH,
                        severity="CRITICAL",
                        subject_id=page_tag,
                        evidence=(
                            f"PNG {w}x{h} != esperado "
                            f"{scene.expected_px_width}x{scene.expected_px_height}"
                        ),
                    )
                )
        except ValueError as exc:
            detections.append(
                FailureDetection(
                    detector_id="cm02.png_valid",
                    category=FailureCategory.DIMENSION_MISMATCH,
                    severity="CRITICAL",
                    subject_id=page_tag,
                    evidence=str(exc),
                )
            )

    if detections:
        return ComicOracleResult(
            criterion_id="CM-02",
            passed=False,
            reason=f"{len(detections)} fallo(s) estructurales en lámina {page_tag}",
            detections=tuple(detections),
        )
    return ComicOracleResult(
        criterion_id="CM-02",
        passed=True,
        reason=(
            f"Lámina {page_tag} válida: SVG sin <text> y PNG "
            f"{scene.expected_px_width}x{scene.expected_px_height} px"
        ),
    )


def evaluate_cm03_panels_integrity(
    *,
    panel_paths: list[Path],
    expected_count: int,
    page_num: int,
) -> ComicOracleResult:
    """
    CM-03: Verifica conteo exacto de viñetas e integridad binaria (JPEG/PNG).
    """
    detections: list[FailureDetection] = []
    page_tag = f"P{page_num:02d}"

    if len(panel_paths) != expected_count:
        detections.append(
            FailureDetection(
                detector_id="cm03.panel_count",
                category=FailureCategory.SCHEMA_PARSE,
                severity="CRITICAL",
                subject_id=page_tag,
                evidence=(
                    f"Conteo de viñetas {len(panel_paths)} != esperado {expected_count}"
                ),
            )
        )

    for idx, p in enumerate(panel_paths, start=1):
        panel_id = f"{page_tag}-V{idx:02d}"
        if not p.is_file():
            detections.append(
                FailureDetection(
                    detector_id="cm03.panel_exists",
                    category=FailureCategory.SCHEMA_PARSE,
                    severity="CRITICAL",
                    subject_id=panel_id,
                    evidence=f"Archivo de viñeta ausente: {p}",
                )
            )
            continue
        header = p.read_bytes()[:8]
        is_jpg = header[:2] == b"\xff\xd8"
        is_png = header == b"\x89PNG\r\n\x1a\n"
        if not (is_jpg or is_png):
            detections.append(
                FailureDetection(
                    detector_id="cm03.panel_format",
                    category=FailureCategory.SCHEMA_PARSE,
                    severity="CRITICAL",
                    subject_id=panel_id,
                    evidence=f"Formato de imagen inválido en {p.name}",
                )
            )

    if detections:
        return ComicOracleResult(
            criterion_id="CM-03",
            passed=False,
            reason=f"{len(detections)} fallo(s) de integridad de viñetas en {page_tag}",
            detections=tuple(detections),
        )
    return ComicOracleResult(
        criterion_id="CM-03",
        passed=True,
        reason=f"{expected_count}/{expected_count} viñetas válidas para {page_tag}",
    )
