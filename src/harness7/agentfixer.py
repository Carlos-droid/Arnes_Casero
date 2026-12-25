from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import Field

from harness7.contracts import StrictModel
from harness7.learning import LearningRegistry

SeverityLevel = Literal["CRITICAL", "MAJOR", "MINOR"]
FixTarget = Literal[
    "PROMPT_TEMPLATE",
    "ANCHOR_SELECTION",
    "ASSEMBLER",
    "POST_PROCESS",
    "TOOL_CONFIG",
    "POLICY",
]


class FailureRule(StrictModel):
    """Regla inyectable por plugin para diagnosticar una categoría de fallo."""

    root_cause: str = Field(min_length=1)
    target: FixTarget
    action: str = Field(min_length=1)
    prompt_patch: str = Field(min_length=1)
    policy_gap: bool = False


class FailureDetection(StrictModel):
    """Detección individual emitida por un oráculo determinista o evaluador."""

    detector_id: str = Field(min_length=1)
    category: str = Field(min_length=1)
    severity: SeverityLevel
    subject_id: str = Field(min_length=1)
    evidence: str = Field(min_length=1)
    rule_based: bool = True


class RootCauseDiagnosis(StrictModel):
    """Diagnóstico de causa raíz asociado a una detección."""

    category: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    root_cause: str = Field(min_length=1)
    policy_gap: bool = False


class FixRecommendation(StrictModel):
    """
    Recomendación accionable de reparación (Regla 4: estrictamente advisory_only).
    """

    recommendation_id: str = Field(min_length=1)
    category: str = Field(min_length=1)
    target: FixTarget
    action: str = Field(min_length=1)
    prompt_patch: str = Field(min_length=1)
    advisory_only: Literal[True] = True


class AgentFixerReport(StrictModel):
    """Informe estructurado Detección -> Causa Raíz -> Recomendación de Fix."""

    run_id: str = Field(min_length=1)
    detections: tuple[FailureDetection, ...]
    diagnoses: tuple[RootCauseDiagnosis, ...]
    recommendations: tuple[FixRecommendation, ...]
    recorded_incident_ids: tuple[str, ...] = ()


_DEFAULT_FALLBACK_RULE = FailureRule(
    root_cause="Categoría de fallo no registrada en el catálogo inyectado.",
    target="PROMPT_TEMPLATE",
    action="Revisar la evidencia del detector y registrar la regla en el plugin.",
    prompt_patch="Follow the strict domain contract and fix the reported evidence.",
    policy_gap=False,
)


def diagnose_and_recommend(
    *,
    run_id: str,
    detections: list[FailureDetection],
    catalog: Mapping[str, FailureRule],
    learning_registry: LearningRegistry | None = None,
    criterion_id: str = "L-01",
) -> AgentFixerReport:
    """
    Motor genérico AgentFixer (agnóstico de dominio):
    clasifica detecciones usando un catálogo de reglas inyectado, infiere causa
    raíz, genera parches advisory_only y opcionalmente persiste incidentes en
    LearningRegistry (L-01).
    """
    diagnoses: list[RootCauseDiagnosis] = []
    recommendations: list[FixRecommendation] = []
    incident_ids: list[str] = []

    for idx, det in enumerate(detections, start=1):
        rule = catalog.get(det.category, _DEFAULT_FALLBACK_RULE)
        diagnoses.append(
            RootCauseDiagnosis(
                category=det.category,
                subject_id=det.subject_id,
                root_cause=rule.root_cause,
                policy_gap=rule.policy_gap,
            )
        )
        recommendations.append(
            FixRecommendation(
                recommendation_id=f"fix-{det.category.lower()}-{idx:02d}",
                category=det.category,
                target=rule.target,
                action=rule.action,
                prompt_patch=rule.prompt_patch,
                advisory_only=True,
            )
        )
        if learning_registry is not None:
            inc_id = learning_registry.record_incident(
                run_id=run_id,
                criterion_id=criterion_id,
                summary=f"[{det.category}] {det.subject_id}: {det.evidence}",
                root_cause=rule.root_cause,
                policy_gap=rule.policy_gap,
            )
            incident_ids.append(inc_id)

    return AgentFixerReport(
        run_id=run_id,
        detections=tuple(detections),
        diagnoses=tuple(diagnoses),
        recommendations=tuple(recommendations),
        recorded_incident_ids=tuple(incident_ids),
    )
