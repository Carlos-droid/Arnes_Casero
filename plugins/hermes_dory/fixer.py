from __future__ import annotations

from enum import StrEnum

from harness7.agentfixer import (
    AgentFixerReport,
    FailureDetection,
    FailureRule,
    diagnose_and_recommend,
)
from harness7.learning import LearningRegistry


class HermesDoryFailureCategory(StrEnum):
    """Taxonomía cerrada de fallos del plugin `hermes_dory` (8 categorías)."""

    SPEC_NETWORK_FORBIDDEN = "SPEC_NETWORK_FORBIDDEN"
    DUPLICATE_ITEM_ID = "DUPLICATE_ITEM_ID"
    PATH_ESCAPE = "PATH_ESCAPE"
    MISSING_PILOT_ITEM = "MISSING_PILOT_ITEM"
    UNEXPECTED_PILOT_ITEM = "UNEXPECTED_PILOT_ITEM"
    OUTPUT_DIGEST_MISMATCH = "OUTPUT_DIGEST_MISMATCH"
    TELEMETRY_WORKSPACE_LEAK = "TELEMETRY_WORKSPACE_LEAK"
    SECRET_LEAK = "SECRET_LEAK"


HERMES_DORY_FAILURE_CATALOG: dict[str, FailureRule] = {
    HermesDoryFailureCategory.SPEC_NETWORK_FORBIDDEN.value: FailureRule(
        root_cause="El spec solicita acceso de red, prohibido en sandbox local.",
        target="POLICY",
        action="Fijar allow_network=False antes de iniciar el piloto.",
        prompt_patch="Set allow_network=false; no outbound network access allowed.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.DUPLICATE_ITEM_ID.value: FailureRule(
        root_cause="El spec contiene identificadores item_id repetidos.",
        target="TOOL_CONFIG",
        action="Deduplicar item_id antes de despachar a fase BUILD.",
        prompt_patch="Ensure every HermesDoryInputItem has a unique item_id.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.PATH_ESCAPE.value: FailureRule(
        root_cause="source_ref contiene ruta absoluta o secuencia de escape.",
        target="POLICY",
        action="Normalizar source_ref a rutas relativas seguras sin '..' ni ':'.",
        prompt_patch="Use safe relative paths without '..', ':' or leading slashes.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.MISSING_PILOT_ITEM.value: FailureRule(
        root_cause="La salida del piloto omitió uno o más ítems requeridos.",
        target="ASSEMBLER",
        action="Procesar todos los ítems del spec sin omisiones.",
        prompt_patch="Emit one PilotRecord for every item_id in HermesDorySpec.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.UNEXPECTED_PILOT_ITEM.value: FailureRule(
        root_cause="La salida contiene ítems no declarados o task_ref distinto.",
        target="ASSEMBLER",
        action="Emitir estrictamente los item_id y task_ref declarados en spec.",
        prompt_patch="Do not emit extra item_ids or alter task_ref.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.OUTPUT_DIGEST_MISMATCH.value: FailureRule(
        root_cause="El digest output_sha256 o value_sha256 no coincide con los datos.",
        target="POST_PROCESS",
        action="Recalcular hashes canónicos SHA-256 antes de persistir salida.",
        prompt_patch="Recompute canonical SHA-256 digests for all records.",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.TELEMETRY_WORKSPACE_LEAK.value: FailureRule(
        root_cause="Se escribieron artefactos operativos o telemetría en work_dir.",
        target="TOOL_CONFIG",
        action="Mover telemetría y SQLite operativos fuera del espacio editable.",
        prompt_patch="Write telemetry and ops databases outside work_dir (Rule 7).",
        policy_gap=False,
    ),
    HermesDoryFailureCategory.SECRET_LEAK.value: FailureRule(
        root_cause="Se detectó un patrón de credencial o clave privada en work_dir.",
        target="POLICY",
        action="Eliminar credenciales del workspace y rotar secretos expuestos.",
        prompt_patch="Never write API keys or private keys into workspace files.",
        policy_gap=False,
    ),
}


def diagnose_hermes_dory_failures(
    *,
    run_id: str,
    detections: list[FailureDetection],
    learning_registry: LearningRegistry | None = None,
    criterion_id: str = "HD-02",
) -> AgentFixerReport:
    """Invoca el motor genérico AgentFixer con la taxonomía de `hermes_dory`."""
    return diagnose_and_recommend(
        run_id=run_id,
        detections=detections,
        catalog=HERMES_DORY_FAILURE_CATALOG,
        learning_registry=learning_registry,
        criterion_id=criterion_id,
    )

