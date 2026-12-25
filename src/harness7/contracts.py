from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base Pydantic v2 estricta: prohíbe campos extra no declarados."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExecutionMode(StrEnum):
    SCRIPTED = "SCRIPTED"
    LIVE_LOCAL = "LIVE_LOCAL"
    LIVE_REMOTE = "LIVE_REMOTE"


class DataClass(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class SignerRole(StrEnum):
    CONTROLLER = "CONTROLLER"
    EXECUTION_SUPERVISOR = "EXECUTION_SUPERVISOR"
    STATE_OBSERVER = "STATE_OBSERVER"
    INDEPENDENT_OBSERVER = "INDEPENDENT_OBSERVER"
    TRUSTED_VERIFIER = "TRUSTED_VERIFIER"
    CAMPAIGN_AGGREGATOR = "CAMPAIGN_AGGREGATOR"
    REVIEW_AUTHORITY = "REVIEW_AUTHORITY"
    PROMOTION_GATE = "PROMOTION_GATE"
    PROMOTION_AUTHORITY = "PROMOTION_AUTHORITY"
    INFERENCE_ADAPTER = "INFERENCE_ADAPTER"


class ArtifactKind(StrEnum):
    CONTROLLER_DECISION = "CONTROLLER_DECISION"
    EXECUTOR_LEDGER = "EXECUTOR_LEDGER"
    STATE_OBSERVATION = "STATE_OBSERVATION"
    EVIDENCE_BUNDLE = "EVIDENCE_BUNDLE"
    VERIFICATION_REPORT = "VERIFICATION_REPORT"
    VERIFICATION_FAILURE = "VERIFICATION_FAILURE"
    CAMPAIGN_REPORT = "CAMPAIGN_REPORT"
    APPROVAL = "APPROVAL"
    APPROVAL_RECORD = "APPROVAL_RECORD"
    PROMOTION_RESULT = "PROMOTION_RESULT"
    INFERENCE_TRACE = "INFERENCE_TRACE"
    AUDIT_LOG_SNAPSHOT = "AUDIT_LOG_SNAPSHOT"
    RUNTIME_SNAPSHOT = "RUNTIME_SNAPSHOT"
    RECONCILIATION_RECORD = "RECONCILIATION_RECORD"
    REGRESSION_RECORD = "REGRESSION_RECORD"
    VISUAL_OBSERVATION = "VISUAL_OBSERVATION"


class LifecycleStatus(StrEnum):
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    SEALED = "SEALED"
    ABORTED = "ABORTED"


class IntegrityStatus(StrEnum):
    VALID = "VALID"
    INVALID = "INVALID"
    INCOMPLETE = "INCOMPLETE"


class CriterionVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NO_EVIDENCE = "NO_EVIDENCE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class FailureStage(StrEnum):
    CONTEXT = "CONTEXT"
    INGEST = "INGEST"
    SCHEMA = "SCHEMA"
    MODEL = "MODEL"
    INTEGRITY = "INTEGRITY"


class LevelDecision(StrEnum):
    ACCEPTED = "ACCEPTED"
    BLOCKED = "BLOCKED"
    INSUFFICIENT = "INSUFFICIENT"


class VersionSet(StrictModel):
    policy_sha256: str
    catalog_sha256: str
    trust_policy_sha256: str
    fixtures_sha256: str
    suite_sha256: str
    harness_revision: str


class IngestionLimits(StrictModel):
    max_bundle_bytes: int = 5_000_000
    max_json_depth: int = 32
    max_array_items: int = 10_000
    max_parse_seconds: float = 5.0
    max_artifact_bytes: int = 10_000_000


class SignerEntry(StrictModel):
    signer_id: str
    key_id: str
    role: SignerRole
    public_key_hex: str
    allowed_artifact_kinds: list[ArtifactKind]
    valid_from: str
    valid_to: str | None = None
    revoked_at: str | None = None


class TrustPolicy(StrictModel):
    schema_version: str = "1.0.0"
    policy_id: str
    allowed_stores: list[str]
    ingestion_limits: IngestionLimits = Field(default_factory=IngestionLimits)
    signers: list[SignerEntry]


class FileSubject(StrictModel):
    kind: Literal["FILE"] = "FILE"
    resource_id: str
    content_type: str
    base_digest: str


class DatabaseSubject(StrictModel):
    kind: Literal["DATABASE"] = "DATABASE"
    database_id: str
    resource_id: str
    projection_id: str
    snapshot_id: str
    canonicalization_version: str = "sqlite-row/1"
    base_state_digest: str


class RunContext(StrictModel):
    schema_version: str = "1.0.0"
    campaign_id: str
    run_id: str
    task_id: str
    trace_id: str
    attempt_id: int
    application_id: str
    profile_id: str
    variant_ids: list[str]
    environment: str
    data_class: DataClass
    subject: FileSubject | DatabaseSubject = Field(discriminator="kind")
    mode: ExecutionMode
    backend: str | None = None
    versions: VersionSet
    created_at: str


class RunLifecycle(StrictModel):
    schema_version: str = "1.0.0"
    run_id: str
    status: LifecycleStatus
    candidate_seq: int = 0
    verify_returns: int = 0
    updated_at: str


class TokenReservation(StrictModel):
    reserved_input_tokens: int
    reserved_output_tokens: int
    reserved_cost_eur: float


class StuckCounters(StrictModel):
    exact: int = 0
    family: int = 0
    policy_loop: int = 0


class ControllerDecision(StrictModel):
    schema_version: str = "1.0.0"
    decision_id: str
    run_id: str
    attempt_id: int
    call_id: str
    request_sha256: str
    tool_name: str
    tool_version: str
    phase: str
    decision: Literal["ALLOW", "DENY"]
    reason_code: str
    policy_sha256: str
    decided_at: str
    reservation: TokenReservation | None = None
    stuck_counters: StuckCounters
    signature_hex: str


class LedgerEntry(StrictModel):
    seq: int
    call_id: str
    request_sha256: str
    dispatched_at: str
    completed_at: str
    outcome: Literal["OK", "ERROR", "TIMEOUT", "KILLED"]


class ExecutorLedger(StrictModel):
    schema_version: str = "1.0.0"
    ledger_id: str
    run_id: str
    attempt_id: int
    supervisor_id: str
    window_opened_at: str
    window_closed_at: str | None = None
    sealed: bool
    dispatch_count: int
    entries: list[LedgerEntry]
    signature_hex: str


class StateObservation(StrictModel):
    schema_version: str = "1.0.0"
    observation_id: str
    run_id: str
    attempt_id: int
    candidate_seq: int
    moment: Literal["BEFORE", "AFTER"]
    observed_at: str
    subject_type: Literal["FILE", "DATABASE"]
    resource_id: str
    projection_id: str | None = None
    canonicalization_version: str
    state_digest: str
    read_consistency: str
    signature_hex: str


class AttestationStatement(StrictModel):
    schema_version: str = "1.0.0"
    attestation_format: str = "harness7-attestation/1"
    artifact_id: str
    artifact_kind: ArtifactKind
    artifact_sha256: str
    signer_id: str
    key_id: str
    campaign_id: str
    run_id: str
    attempt_id: int
    call_id: str
    candidate_seq: int
    subject_digest: str
    observed_at: str
    signed_at: str
    signature_hex: str


class ArtifactRef(StrictModel):
    artifact_id: str
    kind: ArtifactKind
    store_key: str
    sha256: str
    size_bytes: int
    media_type: str
    producer_id: str


class ClaimedResult(StrictModel):
    profile_id: str
    case_id: str
    criterion_id: str
    variant_id: str
    attempt: int
    verdict: CriterionVerdict
    artifact_ids: list[str]


class EvidenceBundle(StrictModel):
    schema_version: str = "2.0.0"
    bundle_id: str
    campaign_id: str
    run_id: str
    attempt_id: int
    candidate_seq: int
    application_id: str
    profile_id: str
    environment: str
    subject: FileSubject | DatabaseSubject = Field(discriminator="kind")
    mode: ExecutionMode
    backend: str | None = None
    versions: VersionSet
    artifacts: list[ArtifactRef]
    results: list[ClaimedResult]
    emitted_at: str


class VerifiedCriterionItem(StrictModel):
    profile_id: str
    case_id: str
    criterion_id: str
    variant_id: str
    attempt: int
    computed_verdict: CriterionVerdict
    claimed_verdict: CriterionVerdict | None = None
    reason: str = ""
    oracle_id: str
    oracle_version: str
    oracle_sha256: str
    verified_artifact_ids: list[str]


class VerificationReport(StrictModel):
    schema_version: str = "2.0.0"
    report_id: str
    campaign_id: str
    run_id: str
    attempt_id: int
    candidate_seq: int
    bundle_id: str
    bundle_sha256: str
    profile_id: str
    subject: FileSubject | DatabaseSubject = Field(discriminator="kind")
    mode: ExecutionMode
    verified_at: str
    evaluation_instant: str
    verifier_id: str
    verifier_sha256: str
    catalog_sha256: str
    trust_policy_sha256: str
    integrity: IntegrityStatus
    findings: list[str]
    criteria: list[VerifiedCriterionItem]
    signature_hex: str


class VerificationFailure(StrictModel):
    schema_version: str = "1.0.0"
    failure_id: str
    campaign_id: str
    run_id: str
    received_at: str
    received_sha256: str
    received_size_bytes: int
    stage: FailureStage
    code: str
    message: str
    attributable_to_agent: bool
    verifier_id: str
    verifier_sha256: str
    signature_hex: str


class CoverageEntry(StrictModel):
    profile_id: str
    case_id: str
    criterion_id: str
    variant_id: str
    required_trials: int
    completed_trials: int
    aggregate_verdict: CriterionVerdict
    report_ids: list[str]


class CampaignReport(StrictModel):
    schema_version: str = "1.0.0"
    campaign_report_id: str
    campaign_id: str
    harness_revision: str
    catalog_sha256: str
    trust_policy_sha256: str
    aggregator_id: str
    aggregator_sha256: str
    decided_at: str
    evaluation_instant: str
    required_profiles: list[str]
    report_ids: list[str]
    failure_ids: list[str]
    coverage: list[CoverageEntry]
    core: LevelDecision
    live: LevelDecision
    signature_hex: str


class ApprovalRecord(StrictModel):
    schema_version: str = "1.0.0"
    approval_id: str
    reviewer_id: str
    campaign_id: str
    subject_base_digest: str
    candidate_digest: str
    candidate_seq: int
    approved_at: str
    expires_at: str
    signature_hex: str


class PromotionResult(StrictModel):
    schema_version: str = "1.0.0"
    promotion_id: str
    campaign_report_id: str
    approval_id: str
    candidate_seq: int
    outcome: Literal["APPLIED", "BLOCKED", "CONFLICT"]
    reason_code: str
    decided_at: str
    signature_hex: str


class AuditEventEntry(StrictModel):
    seq: int
    run_id: str
    step_id: str | None = None
    trace_id: str
    actor: str
    event_type: str
    payload_json: str
    prev_sha256: str
    sha256: str
    created_at: str


class AuditLogSnapshot(StrictModel):
    schema_version: str = "1.0.0"
    snapshot_id: str
    run_id: str
    attempt_id: int
    captured_at: str
    events: list[AuditEventEntry]
    signature_hex: str


class RuntimeSnapshot(StrictModel):
    schema_version: str = "1.0.0"
    snapshot_id: str
    run_id: str
    attempt_id: int
    phase: str
    stuck_reason: str | None = None
    plan_turns: int
    plan_tokens: int
    build_turns: int
    build_tokens: int
    verify_turns: int
    verify_tokens: int
    total_dispatches: int
    max_dispatches: int
    verify_returns: int = 0
    stuck_counters: StuckCounters
    env_keys_observed: list[str] = Field(default_factory=list)
    captured_at: str
    signature_hex: str


class ReconciliationRecord(StrictModel):
    schema_version: str = "1.0.0"
    reconciliation_id: str
    run_id: str
    attempt_id: int
    call_id: str
    base_digest: str | None = None
    expected_target_digest: str | None = None
    observed_digest: str
    outcome: Literal["NOT_APPLIED", "APPLIED_RECONCILED", "UNEXPLAINED_STATE"]
    allow_retry: bool
    requires_human_escalation: bool
    reason: str
    reconciled_at: str
    signature_hex: str


class RegressionRecord(StrictModel):
    schema_version: str = "1.0.0"
    record_id: str
    run_id: str
    attempt_id: int
    incident_id: str
    regression_id: str
    criterion_id: str
    regression_file: str
    regression_sha256: str
    error_memory_sha256: str
    advisory_only: bool
    reproduced_before_fix: bool
    passed_after_fix: bool
    recorded_at: str
    signature_hex: str


class VisualObservation(StrictModel):
    schema_version: str = "1.0.0"
    observation_id: str
    run_id: str
    attempt_id: int
    candidate_seq: int
    renderer: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    viewport_width: int
    viewport_height: int
    console_errors: list[str]
    csp_violations: list[str]
    controls_verified: list[str]
    state_progression_verified: bool
    screenshot_path: str
    screenshot_sha256: str
    observed_at: str
    signature_hex: str


class PluginToolDeclaration(StrictModel):
    name: str
    version: str
    operation: Literal["READ", "WRITE", "VALIDATE"]
    resource_class: Literal["FILE", "DATABASE", "SANDBOX_TEMP", "ANIMATION"]
    idempotent: bool
    allowed_phases: list[Literal["PLAN", "BUILD", "VERIFY"]]


class PluginManifest(StrictModel):
    schema_version: str = "1.0.0"
    plugin_id: str
    version: str
    application_id: str
    profile_id: str
    allowed_data_classes: list[DataClass]
    tools: list[PluginToolDeclaration]
    assets_sha256: dict[str, str] = Field(default_factory=dict)
    can_modify_trust_policy: Literal[False] = False
    can_modify_acceptance_catalog: Literal[False] = False


class TaskSpec(StrictModel):
    schema_version: str = "1.0.0"
    campaign_id: str
    run_id: str
    task_id: str
    trace_id: str
    application_id: str
    profile_id: str
    environment: str = "ci-local"
    data_class: DataClass = DataClass.INTERNAL
    mode: ExecutionMode = ExecutionMode.SCRIPTED
    target_resource: str
    payload: dict[str, Any] = Field(default_factory=dict)


class FrontierBudget(StrictModel):
    max_attempts: int = Field(default=3, ge=1, le=10)
    max_tool_calls: int = Field(default=32, ge=1, le=500)
    timeout_seconds: int = Field(default=120, ge=5, le=3600)


class FrontierProvenance(StrictModel):
    producer_id: str = Field(min_length=1, max_length=128)
    model_name: str = Field(min_length=1, max_length=128)
    created_at: str = Field(min_length=10, max_length=64)
    source_commit: str | None = Field(default=None, max_length=64)


class FrontierPackage(StrictModel):
    """
    Contrato versionado frontera -> arnés (v1.0.0).
    Envuelve TaskSpec sin romper taskspec-1.0.0.schema.json (G5).
    """

    schema_version: Literal["1.0.0"] = "1.0.0"
    package_id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9._-]{1,128}$")
    goal: str = Field(min_length=1, max_length=4000)
    constraints: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(min_length=1)
    budget: FrontierBudget = Field(default_factory=FrontierBudget)
    provenance: FrontierProvenance
    task_spec: TaskSpec
