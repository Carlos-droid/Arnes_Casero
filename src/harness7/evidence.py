from __future__ import annotations

import json
import uuid
from typing import Any

from harness7.contracts import (
    ArtifactRef,
    ClaimedResult,
    CriterionVerdict,
    EvidenceBundle,
    RunContext,
)
from harness7.crypto import canonical_json_bytes, utc_now_z


class EvidenceEmitter:
    """
    Construye EvidenceBundle 2.0.0 sin autoridad de decisión ni claves de firma.
    Las reclamaciones (ClaimedResult) son propuestas informativas que T08 ignora
    al calcular computed_verdict.
    """

    def __init__(
        self,
        *,
        context: RunContext,
        candidate_seq: int,
        bundle_id: str | None = None,
    ) -> None:
        self._context = context
        self._candidate_seq = candidate_seq
        self._bundle_id = bundle_id or f"bnd-{context.run_id}-{uuid.uuid4().hex[:8]}"
        self._artifacts: dict[str, ArtifactRef] = {}
        self._results: list[ClaimedResult] = []

    @property
    def bundle_id(self) -> str:
        return self._bundle_id

    def add_artifact(self, ref: ArtifactRef) -> None:
        """Registra una referencia de artefacto ya persistido en ArtifactStore."""
        self._artifacts[ref.artifact_id] = ref

    def add_claim(
        self,
        *,
        case_id: str,
        criterion_id: str,
        variant_id: str,
        verdict: CriterionVerdict,
        artifact_ids: list[str],
        attempt: int | None = None,
    ) -> None:
        """Añade una reclamación no autoritativa para un criterio del catálogo."""
        self._results.append(
            ClaimedResult(
                profile_id=self._context.profile_id,
                case_id=case_id,
                criterion_id=criterion_id,
                variant_id=variant_id,
                attempt=attempt if attempt is not None else self._context.attempt_id,
                verdict=verdict,
                artifact_ids=list(artifact_ids),
            )
        )

    def build_bundle(self, *, emitted_at: str | None = None) -> EvidenceBundle:
        """Construye el modelo EvidenceBundle 2.0.0."""
        return EvidenceBundle(
            schema_version="2.0.0",
            bundle_id=self._bundle_id,
            campaign_id=self._context.campaign_id,
            run_id=self._context.run_id,
            attempt_id=self._context.attempt_id,
            candidate_seq=self._candidate_seq,
            application_id=self._context.application_id,
            profile_id=self._context.profile_id,
            environment=self._context.environment,
            subject=self._context.subject,
            mode=self._context.mode,
            backend=self._context.backend,
            versions=self._context.versions,
            artifacts=list(self._artifacts.values()),
            results=list(self._results),
            emitted_at=emitted_at or utc_now_z(),
        )

    def emit_bytes(self, *, emitted_at: str | None = None) -> bytes:
        """Serializa el EvidenceBundle 2.0.0 a JSON canónico UTF-8."""
        bundle = self.build_bundle(emitted_at=emitted_at)
        raw_dict: dict[str, Any] = json.loads(bundle.model_dump_json())
        return canonical_json_bytes(raw_dict)
