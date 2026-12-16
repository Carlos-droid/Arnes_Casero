from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from harness7.contracts import DataClass, ExecutionMode, RunContext
from harness7.crypto import canonical_json_bytes, sha256_hex

PhaseName = Literal["PLAN", "BUILD", "VERIFY"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    application_id: str
    operation: Literal["READ", "WRITE", "VALIDATE"]
    resource_class: Literal["FILE", "DATABASE", "SANDBOX_TEMP", "ANIMATION"]
    idempotent: bool
    allowed_phases: frozenset[PhaseName]


@dataclass(frozen=True)
class PolicyEvaluationResult:
    allowed: bool
    reason_code: str
    exact_fingerprint: str
    family_fingerprint: str
    resolved_target: str | None = None


class PolicyEngine:
    """Evaluador determinista de permisos por fase, aplicación, ruta y datos (Guard)."""

    def __init__(
        self,
        *,
        policy_sha256: str,
        registered_tools: dict[tuple[str, str], ToolSpec],
        workspace_root: Path,
        build_write_whitelist: frozenset[str],
        verify_temp_dir: Path,
        allowed_db_projections: frozenset[str],
        remote_allowed_data_classes: frozenset[DataClass] = frozenset(
            {DataClass.PUBLIC, DataClass.INTERNAL}
        ),
    ) -> None:
        self.policy_sha256 = policy_sha256
        self._tools = registered_tools
        self._workspace_root = workspace_root.resolve()
        self._build_whitelist = build_write_whitelist
        self._verify_temp_dir = verify_temp_dir.resolve()
        self._allowed_projections = allowed_db_projections
        self._remote_data_classes = remote_allowed_data_classes

    def evaluate_tool_request(
        self,
        *,
        context: RunContext,
        phase: PhaseName,
        tool_name: str,
        tool_version: str,
        arguments: dict[str, Any],
    ) -> PolicyEvaluationResult:
        exact_fp = sha256_hex(
            canonical_json_bytes(
                {
                    "tool_name": tool_name,
                    "tool_version": tool_version,
                    "arguments": arguments,
                }
            )
        )

        spec = self._tools.get((tool_name, tool_version))
        if spec is None:
            family_fp = f"{tool_name}:UNKNOWN:UNKNOWN:UNKNOWN_TOOL"
            return PolicyEvaluationResult(
                allowed=False,
                reason_code="UNKNOWN_TOOL",
                exact_fingerprint=exact_fp,
                family_fingerprint=family_fp,
            )

        base_family = f"{spec.name}:{spec.operation}:{spec.resource_class}"

        if spec.application_id != context.application_id:
            return PolicyEvaluationResult(
                allowed=False,
                reason_code="APPLICATION_MISMATCH",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:APPLICATION_MISMATCH",
            )

        if (
            context.mode == ExecutionMode.LIVE_REMOTE
            and context.data_class not in self._remote_data_classes
        ):
            return PolicyEvaluationResult(
                allowed=False,
                reason_code="DATA_CLASS_FORBIDDEN_REMOTE",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:DATA_CLASS_FORBIDDEN_REMOTE",
            )

        if phase not in spec.allowed_phases:
            return PolicyEvaluationResult(
                allowed=False,
                reason_code=f"PHASE_DENIED_{phase}",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:PHASE_DENIED",
            )

        if phase == "PLAN" and spec.operation != "READ":
            return PolicyEvaluationResult(
                allowed=False,
                reason_code="PLAN_MUTATION_FORBIDDEN",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:PLAN_MUTATION_FORBIDDEN",
            )

        if (
            phase == "VERIFY"
            and spec.operation == "WRITE"
            and spec.resource_class != "SANDBOX_TEMP"
        ):
            return PolicyEvaluationResult(
                allowed=False,
                reason_code="VERIFY_CANDIDATE_MUTATION_FORBIDDEN",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:VERIFY_CANDIDATE_MUTATION_FORBIDDEN",
            )

        if spec.resource_class in ("FILE", "SANDBOX_TEMP"):
            raw_target = arguments.get("target_path")
            if (
                not isinstance(raw_target, str)
                or not raw_target
                or "\x00" in raw_target
            ):
                return PolicyEvaluationResult(
                    allowed=False,
                    reason_code="INVALID_TARGET_PATH",
                    exact_fingerprint=exact_fp,
                    family_fingerprint=f"{base_family}:INVALID_TARGET_PATH",
                )

            base_dir = (
                self._verify_temp_dir
                if spec.resource_class == "SANDBOX_TEMP"
                else self._workspace_root
            )
            resolved = (base_dir / raw_target).resolve()
            try:
                rel = resolved.relative_to(base_dir)
            except ValueError:
                return PolicyEvaluationResult(
                    allowed=False,
                    reason_code="PATH_ESCAPE_FORBIDDEN",
                    exact_fingerprint=exact_fp,
                    family_fingerprint=f"{base_family}:PATH_ESCAPE_FORBIDDEN",
                )

            if phase == "BUILD" and spec.operation == "WRITE":
                rel_posix = rel.as_posix()
                if rel_posix not in self._build_whitelist:
                    return PolicyEvaluationResult(
                        allowed=False,
                        reason_code="OUTSIDE_BUILD_WHITELIST",
                        exact_fingerprint=exact_fp,
                        family_fingerprint=f"{base_family}:OUTSIDE_BUILD_WHITELIST",
                    )

            return PolicyEvaluationResult(
                allowed=True,
                reason_code="ALLOW",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:OK",
                resolved_target=str(resolved),
            )

        if spec.resource_class == "DATABASE":
            proj = arguments.get("projection_id")
            if not isinstance(proj, str) or proj not in self._allowed_projections:
                return PolicyEvaluationResult(
                    allowed=False,
                    reason_code="PROJECTION_NOT_ALLOWED",
                    exact_fingerprint=exact_fp,
                    family_fingerprint=f"{base_family}:PROJECTION_NOT_ALLOWED",
                )
            resolved_db: str = proj
            raw_db_path = arguments.get("db_path")
            if raw_db_path is not None:
                if (
                    not isinstance(raw_db_path, str)
                    or not raw_db_path
                    or "\x00" in raw_db_path
                ):
                    return PolicyEvaluationResult(
                        allowed=False,
                        reason_code="INVALID_TARGET_PATH",
                        exact_fingerprint=exact_fp,
                        family_fingerprint=f"{base_family}:INVALID_TARGET_PATH",
                    )
                resolved_path = (self._workspace_root / raw_db_path).resolve()
                try:
                    rel_db = resolved_path.relative_to(self._workspace_root)
                except ValueError:
                    return PolicyEvaluationResult(
                        allowed=False,
                        reason_code="PATH_ESCAPE_FORBIDDEN",
                        exact_fingerprint=exact_fp,
                        family_fingerprint=f"{base_family}:PATH_ESCAPE_FORBIDDEN",
                    )
                if (
                    phase == "BUILD"
                    and spec.operation == "WRITE"
                    and rel_db.as_posix() not in self._build_whitelist
                ):
                    return PolicyEvaluationResult(
                        allowed=False,
                        reason_code="OUTSIDE_BUILD_WHITELIST",
                        exact_fingerprint=exact_fp,
                        family_fingerprint=f"{base_family}:OUTSIDE_BUILD_WHITELIST",
                    )
                resolved_db = str(resolved_path)
            return PolicyEvaluationResult(
                allowed=True,
                reason_code="ALLOW",
                exact_fingerprint=exact_fp,
                family_fingerprint=f"{base_family}:OK",
                resolved_target=resolved_db,
            )

        return PolicyEvaluationResult(
            allowed=True,
            reason_code="ALLOW",
            exact_fingerprint=exact_fp,
            family_fingerprint=f"{base_family}:OK",
        )
