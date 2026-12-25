from __future__ import annotations

from enum import StrEnum

from harness7.agentfixer import (
    AgentFixerReport,
    FailureDetection,
    FailureRule,
    diagnose_and_recommend,
)
from harness7.learning import LearningRegistry


class ComicFailureCategory(StrEnum):
    """Taxonomía de fallos específica del plugin `comic`."""

    BORDER_LEAK = "BORDER_LEAK"
    TEXT_LEAK = "TEXT_LEAK"
    PALETTE_DRIFT = "PALETTE_DRIFT"
    DIMENSION_MISMATCH = "DIMENSION_MISMATCH"
    ROOM_MIRROR = "ROOM_MIRROR"
    PROP_DUPLICATION = "PROP_DUPLICATION"
    OUTFIT_DRIFT = "OUTFIT_DRIFT"
    ANATOMY_ERROR = "ANATOMY_ERROR"
    SCHEMA_PARSE = "SCHEMA_PARSE"


FailureCategory = ComicFailureCategory

COMIC_FAILURE_CATALOG: dict[str, FailureRule] = {
    ComicFailureCategory.BORDER_LEAK.value: FailureRule(
        root_cause=(
            "El generador incluyó un marco negro exterior dentro del arte de viñeta."
        ),
        target="PROMPT_TEMPLATE",
        action=(
            "Exigir arte full-bleed sin borde y aplicar recorte de seguridad "
            "al ensamblar."
        ),
        prompt_patch=(
            "FULL-BLEED borderless artwork: NO outer black frame or border "
            "around edges."
        ),
    ),
    ComicFailureCategory.TEXT_LEAK.value: FailureRule(
        root_cause=(
            "Se filtró texto, rótulo, cartucho o SFX en un cómic declarado sin texto."
        ),
        target="PROMPT_TEMPLATE",
        action="Reforzar restricción ZERO TEXT y rechazar SVG con elementos <text>.",
        prompt_patch=(
            "ZERO TEXT: No speech bubbles, no captions, no SFX letters, or labels."
        ),
    ),
    ComicFailureCategory.PALETTE_DRIFT.value: FailureRule(
        root_cause=(
            "Deriva cromática fuera de la paleta maestra T1-T4 "
            "(o fondo nocturno en día)."
        ),
        target="ANCHOR_SELECTION",
        action="Anclar la iluminación directamente a la viñeta previa de la escena.",
        prompt_patch=(
            "STRICT PALETTE: #F8F0E3, #E8A135, #4A6A87, #101010. "
            "NO pure saturated greens."
        ),
    ),
    ComicFailureCategory.DIMENSION_MISMATCH.value: FailureRule(
        root_cause=(
            "Dimensiones finales en píxeles no coinciden con el formato "
            "17x26 cm 300 DPI."
        ),
        target="ASSEMBLER",
        action="Forzar viewport exacto 2079x3142 px con --force-device-scale-factor=1.",
        prompt_patch="Assert exact output dimensions 2079x3142 px before promotion.",
    ),
    ComicFailureCategory.ROOM_MIRROR.value: FailureRule(
        root_cause=(
            "Conflicto entre múltiples referencias espaciales provocó espejo "
            "de muebles."
        ),
        target="ANCHOR_SELECTION",
        action=(
            "Usar una única ancla espacial por localización y fijar "
            "izquierda/derecha."
        ),
        prompt_patch=(
            "DO NOT mirror room: match spatial anchor furniture left-to-right exactly."
        ),
    ),
    ComicFailureCategory.PROP_DUPLICATION.value: FailureRule(
        root_cause=(
            "Prompt sin cardinalidad explícita causó duplicación de objetos clave."
        ),
        target="PROMPT_TEMPLATE",
        action="Declarar cardinalidad exacta para props críticos en SceneState.",
        prompt_patch=(
            "EXACTLY ONE instance of the key prop; no duplicate props on the floor."
        ),
    ),
    ComicFailureCategory.OUTFIT_DRIFT.value: FailureRule(
        root_cause="Contradicción entre Hoja Maestra y prompt generó vestuario dispar.",
        target="ANCHOR_SELECTION",
        action="Alinear vestuario y accesorios (gafas, pelo, escudo) con Hoja Maestra.",
        prompt_patch=(
            "Match character outfit, hair color, and glasses to Master Model Sheet."
        ),
    ),
    ComicFailureCategory.ANATOMY_ERROR.value: FailureRule(
        root_cause="Artefacto anatómico (extremidades extra) durante pose dinámica.",
        target="POST_PROCESS",
        action="Especificar conteo anatómico explícito y editar la viñeta base.",
        prompt_patch="Clean cartoon anatomy: strictly 2 arms and 2 legs.",
    ),
    ComicFailureCategory.SCHEMA_PARSE.value: FailureRule(
        root_cause="Salida estructurada inválida o incompleta respecto al contrato.",
        target="PROMPT_TEMPLATE",
        action="Validar JSON estricto antes de avanzar de fase.",
        prompt_patch="Return strict schema-compliant JSON with no extra fields.",
    ),
}


def diagnose_comic_failures(
    *,
    run_id: str,
    detections: list[FailureDetection],
    learning_registry: LearningRegistry | None = None,
    criterion_id: str = "CM-03",
) -> AgentFixerReport:
    """Invoca el motor genérico AgentFixer con la taxonomía del plugin `comic`."""
    return diagnose_and_recommend(
        run_id=run_id,
        detections=detections,
        catalog=COMIC_FAILURE_CATALOG,
        learning_registry=learning_registry,
        criterion_id=criterion_id,
    )
