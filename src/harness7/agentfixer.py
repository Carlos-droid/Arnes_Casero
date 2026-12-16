from __future__ import annotations

from enum import StrEnum
from typing import Literal

from harness7.contracts import StrictModel
from harness7.learning import LearningRegistry


class FailureCategory(StrEnum):
    """Taxonomía de fallos detectables (AgentFixer, arXiv:2603.29848v1)."""

    BORDER_LEAK = "BORDER_LEAK"
    TEXT_LEAK = "TEXT_LEAK"
    PALETTE_DRIFT = "PALETTE_DRIFT"
    DIMENSION_MISMATCH = "DIMENSION_MISMATCH"
    ROOM_MIRROR = "ROOM_MIRROR"
    PROP_DUPLICATION = "PROP_DUPLICATION"
    OUTFIT_DRIFT = "OUTFIT_DRIFT"
    ANATOMY_ERROR = "ANATOMY_ERROR"
    SCHEMA_PARSE = "SCHEMA_PARSE"


SeverityLevel = Literal["CRITICAL", "MAJOR", "MINOR"]
FixTarget = Literal["PROMPT_TEMPLATE", "ANCHOR_SELECTION", "ASSEMBLER", "POST_PROCESS"]


class FailureDetection(StrictModel):
    """Detección individual emitida por un oráculo determinista o juez visual."""

    detector_id: str
    category: FailureCategory
    severity: SeverityLevel
    subject_id: str
    evidence: str
    rule_based: bool = True


class RootCauseDiagnosis(StrictModel):
    """Diagnóstico de causa raíz asociado a una detección."""

    category: FailureCategory
    subject_id: str
    root_cause: str
    policy_gap: bool = False


class FixRecommendation(StrictModel):
    """
    Recomendación accionable de reparación (Regla 4: estrictamente advisory_only).
    """

    recommendation_id: str
    category: FailureCategory
    target: FixTarget
    action: str
    prompt_patch: str
    advisory_only: Literal[True] = True


class AgentFixerReport(StrictModel):
    """Informe estructurado Detección -> Causa Raíz -> Recomendación de Fix."""

    run_id: str
    detections: tuple[FailureDetection, ...]
    diagnoses: tuple[RootCauseDiagnosis, ...]
    recommendations: tuple[FixRecommendation, ...]
    recorded_incident_ids: tuple[str, ...] = ()


_ROOT_CAUSE_MAP: dict[FailureCategory, tuple[str, FixTarget, str, str]] = {
    FailureCategory.BORDER_LEAK: (
        "El generador incluyó un marco negro exterior dentro del arte de viñeta.",
        "PROMPT_TEMPLATE",
        "Exigir arte full-bleed sin borde y aplicar recorte de seguridad al ensamblar.",
        "FULL-BLEED borderless artwork: NO outer black frame or border around edges.",
    ),
    FailureCategory.TEXT_LEAK: (
        "Se filtró texto, rótulo, cartucho o SFX en un cómic declarado sin texto.",
        "PROMPT_TEMPLATE",
        "Reforzar restricción ZERO TEXT y rechazar SVG con elementos <text>.",
        "ZERO TEXT: No speech bubbles, no captions, no SFX letters, or labels.",
    ),
    FailureCategory.PALETTE_DRIFT: (
        "Deriva cromática fuera de la paleta maestra T1-T4 (o fondo nocturno en día).",
        "ANCHOR_SELECTION",
        "Anclar la iluminación directamente a la viñeta previa de la misma escena.",
        "STRICT PALETTE: #F8F0E3, #E8A135, #4A6A87, #101010. NO pure saturated greens.",
    ),
    FailureCategory.DIMENSION_MISMATCH: (
        "Dimensiones finales en píxeles no coinciden con el formato 17x26 cm 300 DPI.",
        "ASSEMBLER",
        "Forzar viewport exacto 2079x3142 px con --force-device-scale-factor=1.",
        "Assert exact output dimensions 2079x3142 px before promotion.",
    ),
    FailureCategory.ROOM_MIRROR: (
        "Conflicto entre múltiples referencias espaciales provocó espejo de muebles.",
        "ANCHOR_SELECTION",
        "Usar una única ancla espacial por localización y fijar izquierda/derecha.",
        "DO NOT mirror room: match spatial anchor furniture left-to-right exactly.",
    ),
    FailureCategory.PROP_DUPLICATION: (
        "Prompt sin cardinalidad explícita causó duplicación de objetos clave.",
        "PROMPT_TEMPLATE",
        "Declarar cardinalidad exacta para props críticos en SceneState.",
        "EXACTLY ONE instance of the key prop; no duplicate props on the floor.",
    ),
    FailureCategory.OUTFIT_DRIFT: (
        "Contradicción entre Hoja Maestra y prompt generó vestuario dispar.",
        "ANCHOR_SELECTION",
        "Alinear vestuario y accesorios (gafas, pelo, escudo) con Hoja Maestra.",
        "Match character outfit, hair color, and glasses to Master Model Sheet.",
    ),
    FailureCategory.ANATOMY_ERROR: (
        "Artefacto anatómico (extremidades extra) durante pose dinámica.",
        "POST_PROCESS",
        "Especificar conteo anatómico explícito y editar la viñeta sobre la base.",
        "Clean cartoon anatomy: strictly 2 arms and 2 legs.",
    ),
    FailureCategory.SCHEMA_PARSE: (
        "Salida estructurada inválida o incompleta respecto al contrato Pydantic.",
        "PROMPT_TEMPLATE",
        "Validar JSON estricto antes de avanzar de fase.",
        "Return strict schema-compliant JSON with no extra fields.",
    ),
}


def diagnose_and_recommend(
    *,
    run_id: str,
    detections: list[FailureDetection],
    learning_registry: LearningRegistry | None = None,
    criterion_id: str = "CM-03",
) -> AgentFixerReport:
    """
    Ejecuta el ciclo AgentFixer: clasifica detecciones, infiere causa raíz,
    genera parches accionables (advisory_only) y opcionalmente persiste incidentes
    en LearningRegistry (L-01).
    """
    diagnoses: list[RootCauseDiagnosis] = []
    recommendations: list[FixRecommendation] = []
    incident_ids: list[str] = []

    for idx, det in enumerate(detections, start=1):
        root_cause, target, action, prompt_patch = _ROOT_CAUSE_MAP[det.category]
        diagnoses.append(
            RootCauseDiagnosis(
                category=det.category,
                subject_id=det.subject_id,
                root_cause=root_cause,
                policy_gap=False,
            )
        )
        recommendations.append(
            FixRecommendation(
                recommendation_id=f"fix-{det.category.value.lower()}-{idx:02d}",
                category=det.category,
                target=target,
                action=action,
                prompt_patch=prompt_patch,
                advisory_only=True,
            )
        )
        if learning_registry is not None:
            inc_id = learning_registry.record_incident(
                run_id=run_id,
                criterion_id=criterion_id,
                summary=f"[{det.category.value}] {det.subject_id}: {det.evidence}",
                root_cause=root_cause,
                policy_gap=False,
            )
            incident_ids.append(inc_id)

    return AgentFixerReport(
        run_id=run_id,
        detections=tuple(detections),
        diagnoses=tuple(diagnoses),
        recommendations=tuple(recommendations),
        recorded_incident_ids=tuple(incident_ids),
    )
