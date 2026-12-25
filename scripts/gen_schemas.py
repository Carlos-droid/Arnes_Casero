from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from harness7.contracts import (
    ApprovalRecord,
    AttestationStatement,
    AuditLogSnapshot,
    CampaignReport,
    ControllerDecision,
    EvidenceBundle,
    ExecutorLedger,
    FrontierPackage,
    IngestionLimits,
    PluginManifest,
    PromotionResult,
    ReconciliationRecord,
    RegressionRecord,
    RunContext,
    RunLifecycle,
    RuntimeSnapshot,
    StateObservation,
    TaskSpec,
    TrustPolicy,
    VerificationFailure,
    VerificationReport,
    VersionSet,
    VisualObservation,
)

SCHEMA_MODELS: list[tuple[type[BaseModel], str, str]] = [
    (RunContext, "runcontext", "1.0.0"),
    (RunLifecycle, "runlifecycle", "1.0.0"),
    (TrustPolicy, "trustpolicy", "1.0.0"),
    (ControllerDecision, "controllerdecision", "1.0.0"),
    (ExecutorLedger, "executorledger", "1.0.0"),
    (StateObservation, "stateobservation", "1.0.0"),
    (AttestationStatement, "attestationstatement", "1.0.0"),
    (EvidenceBundle, "evidencebundle", "2.0.0"),
    (VerificationReport, "verificationreport", "2.0.0"),
    (VerificationFailure, "verificationfailure", "1.0.0"),
    (CampaignReport, "campaignreport", "1.0.0"),
    (ApprovalRecord, "approvalrecord", "1.0.0"),
    (PromotionResult, "promotionresult", "1.0.0"),
    (VersionSet, "versionset", "1.0.0"),
    (IngestionLimits, "ingestionlimits", "1.0.0"),
    (AuditLogSnapshot, "auditlogsnapshot", "1.0.0"),
    (RuntimeSnapshot, "runtimesnapshot", "1.0.0"),
    (ReconciliationRecord, "reconciliationrecord", "1.0.0"),
    (RegressionRecord, "regressionrecord", "1.0.0"),
    (VisualObservation, "visualobservation", "1.0.0"),
    (PluginManifest, "pluginmanifest", "1.0.0"),
    (TaskSpec, "taskspec", "1.0.0"),
    (FrontierPackage, "frontierpackage", "1.0.0"),
]


def generate_schemas(output_dir: Path) -> list[Path]:
    """Materializa los 15 JSON Schema 2020-12 en output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for model_cls, name, version in SCHEMA_MODELS:
        schema: dict[str, Any] = model_cls.model_json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        out_path = output_dir / f"{name}-{version}.schema.json"
        out_path.write_text(
            json.dumps(schema, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(out_path)
    return written


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    paths = generate_schemas(root / "schemas")
    print(f"Generados {len(paths)} esquemas JSON Schema 2020-12 en {root / 'schemas'}")


if __name__ == "__main__":
    main()
