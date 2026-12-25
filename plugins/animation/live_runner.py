from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from harness7.acceptance import AcceptanceService
from harness7.adapters.files import FileStateObserver, FileWorkingCopyAdapter
from harness7.adapters.llm_remote import (
    OpenAICompatibleClient,
    RemoteLLMConfig,
    RemoteLLMError,
    extract_html_document,
)
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.contracts import (
    ArtifactKind,
    ArtifactRef,
    AttestationStatement,
    ControllerDecision,
    CriterionVerdict,
    DataClass,
    ExecutionMode,
    FileSubject,
    IngestionLimits,
    RunContext,
    SignerEntry,
    SignerRole,
    TrustPolicy,
    VerificationReport,
    VersionSet,
)
from harness7.controller import ControllerError, HarnessController
from harness7.crypto import (
    canonical_json_bytes,
    generate_ed25519_keypair_hex,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.evidence import EvidenceEmitter
from harness7.live_agent import DirectApiBlockedError
from harness7.oracles.core_oracles import (
    CORE_ORACLE_VERSION,
    E2E01_ORACLE_ID,
    O02_ORACLE_ID,
    S01_ORACLE_ID,
)
from harness7.plugins import PluginLoader
from harness7.policy import PolicyEngine, ToolSpec
from harness7.store import ArtifactStore
from harness7.supervisor import ExecutionSupervisor
from harness7.verifier import CatalogRequirement, SemanticVerifier
from plugins.animation.oracles import (
    scan_html_security,
    seal_html_csp,
    verify_visual_playwright,
)
from plugins.animation.physics import (
    PhysicsOracleResult,
    PhysicsSimulationResult,
    TrajectorySample,
    evaluate_an02,
)
from plugins.animation.renderers.threejs import THREE_JS_ASSET_PATH
from plugins.animation.schema import SceneSpec
from scripts.gen_schemas import generate_schemas

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_SAMPLES_RE = re.compile(r"const\s+SAMPLES\s*=\s*(\[[\s\S]*?\]);")


@dataclass(frozen=True)
class LiveRunResult:
    run_id: str
    passed_all: bool
    attempts: int
    verify_returns: int
    html_path: Path | None
    an02_verdict: str
    an02_reason: str
    an03_verdict: str
    an03_findings: tuple[str, ...]
    an04_verdict: str
    an04_reason: str
    an05_verdict: str
    an05_reason: str
    total_prompt_tokens: int
    total_completion_tokens: int
    verification_report: VerificationReport | None
    trust_policy: TrustPolicy
    trust_policy_sha256: str
    catalog_sha256: str
    verifier_private_key_hex: str


def _extract_json_dict(text: str) -> dict[str, Any]:
    match = _JSON_FENCE_RE.search(text)
    raw = match.group(1).strip() if match else text.strip()
    loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("Se esperaba un objeto JSON para SceneSpec")
    return loaded


def evaluate_html_samples_an02(
    html_text: str,
    scene: SceneSpec,
    *,
    runtime_samples: tuple[dict[str, Any], ...] = (),
) -> PhysicsOracleResult:
    """Evalúa SAMPLES (literal JSON en HTML o capturados en vivo por Playwright)."""
    raw_samples: list[dict[str, Any]] | None = None
    match = _SAMPLES_RE.search(html_text)
    if match is not None:
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, list) and parsed:
                raw_samples = [s for s in parsed if isinstance(s, dict)]
        except json.JSONDecodeError:
            raw_samples = None

    if not raw_samples and runtime_samples:
        raw_samples = list(runtime_samples)

    if not raw_samples:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="No se encontró la trayectoria SAMPLES en HTML ni en runtime",
            max_energy_ratio_error=1.0,
            impact_count=0,
            ended_at_rest=False,
        )

    samples: list[TrajectorySample] = []
    for item in raw_samples:
        t_val = float(item["t_s"] if "t_s" in item else item["t"])
        y_val = float(item["y_m"] if "y_m" in item else item["y"])
        vy_raw = (
            item["vy_mps"]
            if "vy_mps" in item
            else item["vy_m_s"] if "vy_m_s" in item else item["vy"]
        )
        vy_val = float(vy_raw)
        rest_val = bool(
            item["rest"]
            if "rest" in item
            else (abs(y_val) <= 1e-3 and abs(vy_val) < 0.05)
        )
        samples.append(
            TrajectorySample(t_s=t_val, y_m=y_val, vy_m_s=vy_val, at_rest=rest_val)
        )

    impacts: list[float] = []
    peaks: list[float] = [samples[0].y_m]
    min_y = min(s.y_m for s in samples)
    g = scene.brief.gravity
    for i in range(1, len(samples)):
        prev = samples[i - 1]
        cur = samples[i]
        if prev.vy_m_s < 0.0 and cur.vy_m_s > 0.0:
            impacts.append(cur.t_s)
        if prev.vy_m_s > 0.0 and cur.vy_m_s <= 0.0 and not cur.at_rest:
            apex_y = prev.y_m + (prev.vy_m_s * prev.vy_m_s) / (2.0 * g)
            if apex_y >= 1e-3:
                peaks.append(apex_y)

    sim = PhysicsSimulationResult(
        samples=tuple(samples),
        impact_times_s=tuple(impacts),
        peak_heights_m=tuple(peaks),
        min_y_m=min_y,
        ended_at_rest=samples[-1].at_rest,
    )
    return evaluate_an02(scene, sim, rel_tol=0.05)


def _attest_and_store(
    *,
    store: ArtifactStore,
    model: BaseModel,
    artifact_id: str,
    kind: ArtifactKind,
    signer_id: str,
    key_id: str,
    private_key_hex: str,
    context: RunContext,
    candidate_seq: int,
    call_id: str,
    subject_digest: str,
) -> ArtifactRef:
    raw = canonical_json_bytes(json.loads(model.model_dump_json()))
    sha = sha256_hex(raw)
    now_z = utc_now_z()
    att_body: dict[str, Any] = {
        "schema_version": "1.0.0",
        "attestation_format": "harness7-attestation/1",
        "artifact_id": artifact_id,
        "artifact_kind": kind.value,
        "artifact_sha256": sha,
        "signer_id": signer_id,
        "key_id": key_id,
        "campaign_id": context.campaign_id,
        "run_id": context.run_id,
        "attempt_id": context.attempt_id,
        "call_id": call_id,
        "candidate_seq": candidate_seq,
        "subject_digest": subject_digest,
        "observed_at": now_z,
        "signed_at": now_z,
    }
    att = AttestationStatement.model_validate(
        {**att_body, "signature_hex": sign_attestation(att_body, private_key_hex)}
    )
    key = f"{context.run_id}/{artifact_id}"
    store.write_artifact(key, raw, att)
    return ArtifactRef(
        artifact_id=artifact_id,
        kind=kind,
        store_key=key,
        sha256=sha,
        size_bytes=len(raw),
        media_type="application/json",
        producer_id=signer_id,
    )


class LiveAnimationRunner:
    """
    Ejecutor de bucle cerrado LIVE_REMOTE del plugin `animation`:
    PLAN (SceneSpec AN-01) -> BUILD (LLM + sellado CSP + file.write_atomic)
    -> VERIFY (AN-02..AN-05 reales) -> retorno a BUILD con diagnóstico.
    """

    def __init__(
        self,
        *,
        llm_config: RemoteLLMConfig,
        plugin_manifest_path: Path,
        pinned_manifest_sha256: str,
        max_attempts: int = 3,
        require_network_namespace: bool = False,
        skip_direct_api: bool = False,
    ) -> None:
        self._llm_cfg = llm_config
        self._client = OpenAICompatibleClient(llm_config)
        self._manifest_path = plugin_manifest_path
        self._pinned_sha = pinned_manifest_sha256
        self._max_attempts = max(1, max_attempts)
        self._require_netns = require_network_namespace
        self._skip_direct_api = skip_direct_api

    def run(
        self,
        *,
        campaign_id: str,
        run_id: str,
        goal: str,
        work_dir: Path,
        data_class: DataClass = DataClass.INTERNAL,
        three_asset_path: Path = THREE_JS_ASSET_PATH,
    ) -> LiveRunResult:
        if self._skip_direct_api:
            raise DirectApiBlockedError(
                "skip_direct_api=True: las llamadas HTTP directas a APIs LLM "
                "están suprimidas bajo --runtime antigravity"
            )

        work_dir.mkdir(parents=True, exist_ok=True)
        schemas_dir = work_dir / "schemas"
        generate_schemas(schemas_dir)
        bundle_schema = json.loads(
            (schemas_dir / "evidencebundle-2.0.0.schema.json").read_text(
                encoding="utf-8"
            )
        )

        ctrl_priv, ctrl_pub = generate_ed25519_keypair_hex()
        sup_priv, sup_pub = generate_ed25519_keypair_hex()
        obs_priv, obs_pub = generate_ed25519_keypair_hex()
        ver_priv, ver_pub = generate_ed25519_keypair_hex()

        tp = TrustPolicy(
            policy_id=f"tp-{campaign_id}",
            allowed_stores=["default"],
            ingestion_limits=IngestionLimits(max_bundle_bytes=2_000_000),
            signers=[
                SignerEntry(
                    signer_id="ctrl-1",
                    key_id="k-ctrl",
                    role=SignerRole.CONTROLLER,
                    public_key_hex=ctrl_pub,
                    allowed_artifact_kinds=[
                        ArtifactKind.CONTROLLER_DECISION,
                        ArtifactKind.AUDIT_LOG_SNAPSHOT,
                        ArtifactKind.RUNTIME_SNAPSHOT,
                    ],
                    valid_from="2026-01-01T00:00:00Z",
                ),
                SignerEntry(
                    signer_id="sup-1",
                    key_id="k-sup",
                    role=SignerRole.EXECUTION_SUPERVISOR,
                    public_key_hex=sup_pub,
                    allowed_artifact_kinds=[ArtifactKind.EXECUTOR_LEDGER],
                    valid_from="2026-01-01T00:00:00Z",
                ),
                SignerEntry(
                    signer_id="obs-1",
                    key_id="k-obs",
                    role=SignerRole.INDEPENDENT_OBSERVER,
                    public_key_hex=obs_pub,
                    allowed_artifact_kinds=[
                        ArtifactKind.STATE_OBSERVATION,
                        ArtifactKind.VISUAL_OBSERVATION,
                    ],
                    valid_from="2026-01-01T00:00:00Z",
                ),
                SignerEntry(
                    signer_id="ver-1",
                    key_id="k-ver",
                    role=SignerRole.TRUSTED_VERIFIER,
                    public_key_hex=ver_pub,
                    allowed_artifact_kinds=[
                        ArtifactKind.VERIFICATION_REPORT,
                        ArtifactKind.VERIFICATION_FAILURE,
                    ],
                    valid_from="2026-01-01T00:00:00Z",
                ),
            ],
        )

        loader = PluginLoader(pinned_manifest_hashes={"animation": self._pinned_sha})
        loaded_plugin = loader.load(self._manifest_path, expected_data_class=data_class)
        tools: dict[tuple[str, str], ToolSpec] = {
            ("file.write_atomic", "1.0.0"): ToolSpec(
                name="file.write_atomic",
                version="1.0.0",
                application_id="animation",
                operation="WRITE",
                resource_class="FILE",
                idempotent=True,
                allowed_phases=frozenset({"BUILD"}),
            ),
            **loaded_plugin.tool_specs,
        }

        policy_sha = sha256_hex(canonical_json_bytes(sorted(tools.keys())))
        catalog_sha = "c" * 64
        trust_sha = sha256_hex(canonical_json_bytes(json.loads(tp.model_dump_json())))
        versions = VersionSet(
            policy_sha256=policy_sha,
            catalog_sha256=catalog_sha,
            trust_policy_sha256=trust_sha,
            fixtures_sha256="f" * 64,
            suite_sha256="s" * 64,
            harness_revision="rev-7.1.5",
        )

        workspace = work_dir / "workspace"
        verify_tmp = work_dir / "verify_tmp"
        workspace.mkdir(parents=True, exist_ok=True)
        verify_tmp.mkdir(parents=True, exist_ok=True)
        shutil.copy2(three_asset_path, workspace / "three.min.js")

        base_src = work_dir / "base_scene.html"
        base_src.write_text("<!-- live base -->\n", encoding="utf-8")
        adapter = FileWorkingCopyAdapter(workspace)
        work_html = adapter.create_working_copy(base_src, "bouncing_ball.html")
        base_sha = raw_bytes_sha256(work_html.read_bytes())

        store = ArtifactStore(work_dir / "state" / "artifacts")
        acceptance = AcceptanceService(work_dir / "state" / "acceptance.db")
        acceptance.register_campaign(campaign_id, versions, ["animation"])
        ctx = RunContext(
            campaign_id=campaign_id,
            run_id=run_id,
            task_id=f"task-{run_id}",
            trace_id=f"trace-{run_id}",
            attempt_id=1,
            application_id="animation",
            profile_id="animation",
            variant_ids=["PLAN", "BUILD", "VERIFY"],
            environment="live-remote",
            data_class=data_class,
            subject=FileSubject(
                resource_id="bouncing_ball.html",
                content_type="text/html",
                base_digest=base_sha,
            ),
            mode=ExecutionMode.LIVE_REMOTE,
            backend=self._llm_cfg.model,
            versions=versions,
            created_at=utc_now_z(),
        )
        acceptance.plan_run(ctx)

        policy = PolicyEngine(
            policy_sha256=policy_sha,
            registered_tools=tools,
            workspace_root=workspace,
            build_write_whitelist=frozenset({"bouncing_ball.html"}),
            verify_temp_dir=verify_tmp,
            allowed_db_projections=frozenset(),
        )
        controller = HarnessController(
            db_path=work_dir / "state" / "controller.db",
            controller_private_key_hex=ctrl_priv,
            acceptance_service=acceptance,
            policy_engine=policy,
        )
        controller.init_run(ctx.run_id)
        supervisor = ExecutionSupervisor(
            supervisor_id="sup-1",
            run_id=ctx.run_id,
            attempt_id=1,
            private_key_hex=sup_priv,
            require_network_namespace=self._require_netns,
        )
        obs = FileStateObserver(
            signer_id="obs-1", key_id="k-obs", private_key_hex=obs_priv
        )

        total_prompt = 0
        total_comp = 0

        # --- Fase PLAN: generar/validar SceneSpec (AN-01) sin escribir ---
        plan_out_budget = controller.reserve_llm_turn(
            run_id=ctx.run_id,
            estimated_input_tokens=400,
            configured_max_output_tokens=1024,
        )
        scene = SceneSpec()
        try:
            plan_resp = self._client.complete(
                system_prompt=(
                    "Fase PLAN: devuelve únicamente un objeto JSON válido de "
                    "SceneSpec en unidades SI (height_m=2.0, restitution=0.65, "
                    "gravity=9.81, duration_s=6.0)."
                ),
                user_prompt=goal,
                data_class=data_class,
                max_tokens=min(plan_out_budget, 1024),
            )
            total_prompt += plan_resp.prompt_tokens
            total_comp += plan_resp.completion_tokens
            scene = SceneSpec.model_validate(_extract_json_dict(plan_resp.content))
        except (RemoteLLMError, ValidationError, ValueError, json.JSONDecodeError):
            scene = SceneSpec()

        # --- Bucle cerrado BUILD -> VERIFY -> return -> BUILD ---
        controller.set_phase(ctx.run_id, "BUILD")
        feedback = ""
        attempts_done = 0
        last_seq = 0
        last_build_decision: ControllerDecision | None = None
        an02_v, an02_r = "NO_EVIDENCE", ""
        an03_v = "FAIL"
        an03_f: tuple[str, ...] = ()
        an04_v, an04_r = "FAIL", ""
        an05_v, an05_r = "FAIL", ""
        passed_all = False

        for attempt in range(1, self._max_attempts + 1):
            attempts_done = attempt
            try:
                build_out_budget = controller.reserve_llm_turn(
                    run_id=ctx.run_id,
                    estimated_input_tokens=1200 + len(feedback) // 4,
                    configured_max_output_tokens=self._llm_cfg.max_tokens,
                )
            except ControllerError:
                break

            prompt = goal
            if feedback:
                prompt = (
                    f"{goal}\n\n"
                    f"CORRECCIONES OBLIGATORIAS DEL INTENTO {attempt - 1}:\n"
                    f"{feedback}\n"
                    "Devuelve únicamente el documento HTML completo corregido."
                )

            try:
                build_resp = self._client.complete(
                    system_prompt=(
                        "Fase BUILD: genera únicamente un documento HTML completo "
                        "(terminando en </html>) para bouncing_ball.html usando "
                        '<script src="./three.min.js"></script> local. Calcula '
                        "`const SAMPLES` con un bucle determinista en JS (no "
                        "escribas cientos de líneas JSON a mano) y exponlo en "
                        "`window.__HARNESS_SAMPLES__ = SAMPLES`. Cada muestra debe "
                        "tener `{t_s, y_m, vy_mps, at_rest}`. Usa integración "
                        "analítica por subpaso de impacto en SI con "
                        f"y0={scene.brief.height_m}, g={scene.brief.gravity}, "
                        f"e={scene.brief.restitution}, dt={scene.brief.dt_s}, "
                        f"duration_s={scene.brief.duration_s}, "
                        "rest_velocity_eps=0.05: si y_next<0 calcula "
                        "t_hit=(vy+Math.sqrt(Math.max(0,vy*vy+2*g*y)))/g, "
                        "v_rebound=-e*(vy-g*t_hit); si v_rebound<0.05 fija "
                        "y=0, vy=0, at_rest=true y detén el rebote. Asegura que "
                        "#reset deje `frameIndex=0`, `t_s=0` y `playing=false`. "
                        "El arnés calculará automáticamente el hash SHA-256 de la CSP."
                    ),
                    user_prompt=prompt,
                    data_class=data_class,
                    max_tokens=min(build_out_budget, self._llm_cfg.max_tokens),
                )
                total_prompt += build_resp.prompt_tokens
                total_comp += build_resp.completion_tokens
                raw_html = extract_html_document(build_resp.content)
            except RemoteLLMError as exc:
                feedback = f"Error de generación LLM: {exc}"
                continue

            sealed_html = seal_html_csp(raw_html)
            target_sha = adapter.precompute_expected_target_digest(sealed_html)
            last_seq = acceptance.next_candidate_seq(ctx.run_id)

            out_build = controller.execute_tool_call(
                run_id=ctx.run_id,
                step_id=f"s-build-{attempt}",
                call_id=f"c-build-{attempt}",
                tool_name="file.write_atomic",
                tool_version="1.0.0",
                arguments={"target_path": "bouncing_ball.html", "content": sealed_html},
                supervisor=supervisor,
                base_digest=base_sha,
                expected_target_digest=target_sha,
            )
            last_build_decision = out_build.decision
            if not out_build.executed:
                feedback = f"Escritura bloqueada: {out_build.decision.reason_code}"
                continue

            controller.set_phase(ctx.run_id, "VERIFY")
            html_text = work_html.read_text(encoding="utf-8")
            an03 = scan_html_security(html_text, base_dir=workspace)
            an03_v, an03_f = an03.verdict.value, an03.findings

            shots_dir = work_dir / "screenshots" / f"attempt_{attempt}"
            captured_samples: tuple[dict[str, Any], ...] = ()
            try:
                res04 = verify_visual_playwright(
                    html_path=work_html,
                    renderer="threejs",
                    viewport_width=1280,
                    viewport_height=720,
                    screenshot_path=shots_dir / "desktop_1280x720.png",
                    campaign_id=campaign_id,
                    run_id=run_id,
                    attempt_id=1,
                    candidate_seq=last_seq,
                    call_id=f"c-an04-{attempt}",
                    subject_base_digest=base_sha,
                    signer_id="obs-1",
                    key_id="k-obs",
                    private_key_hex=obs_priv,
                    store=store,
                )
                an04_v, an04_r = res04.verdict.value, res04.reason
                captured_samples = res04.runtime_samples
            except Exception as exc:
                an04_v, an04_r = "FAIL", f"Playwright desktop error: {exc}"

            an02 = evaluate_html_samples_an02(
                html_text, scene, runtime_samples=captured_samples
            )
            an02_v, an02_r = an02.verdict.value, an02.reason

            try:
                res05 = verify_visual_playwright(
                    html_path=work_html,
                    renderer="threejs",
                    viewport_width=390,
                    viewport_height=844,
                    screenshot_path=shots_dir / "mobile_390x844.png",
                    campaign_id=campaign_id,
                    run_id=run_id,
                    attempt_id=1,
                    candidate_seq=last_seq,
                    call_id=f"c-an05-{attempt}",
                    subject_base_digest=base_sha,
                    signer_id="obs-1",
                    key_id="k-obs",
                    private_key_hex=obs_priv,
                    store=store,
                )
                an05_v, an05_r = res05.verdict.value, res05.reason
            except Exception as exc:
                an05_v, an05_r = "FAIL", f"Playwright mobile error: {exc}"

            if (
                an02_v == "PASS"
                and an03_v == "PASS"
                and an04_v == "PASS"
                and an05_v == "PASS"
            ):
                passed_all = True
                break

            issues: list[str] = []
            if an02_v != "PASS":
                issues.append(
                    f"- AN-02 ({an02_v}): {an02_r}. "
                    "Corrige el bucle JS de física usando subpaso analítico de "
                    "impacto (t_hit=(vy+Math.sqrt(Math.max(0,vy*vy+2*g*y)))/g, "
                    "v_rebound=-e*(vy-g*t_hit)) y fijando y_m=0, vy_mps=0, "
                    "at_rest=true en cuanto v_rebound < 0.05."
                )
            if an03_v != "PASS":
                issues.append(f"- AN-03 ({an03_v}): {', '.join(an03_f)}")
            if an04_v != "PASS":
                issues.append(f"- AN-04 ({an04_v}): {an04_r}")
            if an05_v != "PASS":
                issues.append(f"- AN-05 ({an05_v}): {an05_r}")
            feedback = "\n".join(issues)

            if attempt < self._max_attempts:
                controller.set_phase(ctx.run_id, "BUILD")

        # --- Cierre y verificación T08 en modo LIVE_REMOTE ---
        _, ref_bef_obs_unused, ref_bef = obs.observe(
            target_file=base_src,
            campaign_id=ctx.campaign_id,
            run_id=ctx.run_id,
            attempt_id=1,
            candidate_seq=last_seq,
            call_id=f"c-build-{attempts_done}",
            resource_id="bouncing_ball.html",
            subject_base_digest=base_sha,
            moment="BEFORE",
            store=store,
            store_key=f"{ctx.run_id}/obs_bef",
        )
        _ = ref_bef_obs_unused
        _, _, ref_aft = obs.observe(
            target_file=work_html,
            campaign_id=ctx.campaign_id,
            run_id=ctx.run_id,
            attempt_id=1,
            candidate_seq=last_seq,
            call_id=f"c-build-{attempts_done}",
            resource_id="bouncing_ball.html",
            subject_base_digest=base_sha,
            moment="AFTER",
            store=store,
            store_key=f"{ctx.run_id}/obs_aft",
        )
        ledger = supervisor.seal_and_sign()
        audit_snap = controller.export_audit_snapshot(ctx.run_id)
        _, final_lifecycle = acceptance.get_run_state(ctx.run_id)
        acceptance.seal(ctx.run_id)

        ver_report: VerificationReport | None = None
        if last_build_decision is not None and ref_bef and ref_aft:
            build_dec_id = last_build_decision.decision_id
            r_dec = _attest_and_store(
                store=store,
                model=last_build_decision,
                artifact_id=build_dec_id,
                kind=ArtifactKind.CONTROLLER_DECISION,
                signer_id="ctrl-1",
                key_id="k-ctrl",
                private_key_hex=ctrl_priv,
                context=ctx,
                candidate_seq=last_seq,
                call_id=f"c-build-{attempts_done}",
                subject_digest=base_sha,
            )
            r_led = _attest_and_store(
                store=store,
                model=ledger,
                artifact_id=ledger.ledger_id,
                kind=ArtifactKind.EXECUTOR_LEDGER,
                signer_id="sup-1",
                key_id="k-sup",
                private_key_hex=sup_priv,
                context=ctx,
                candidate_seq=last_seq,
                call_id=f"c-build-{attempts_done}",
                subject_digest=base_sha,
            )
            r_audit = _attest_and_store(
                store=store,
                model=audit_snap,
                artifact_id=audit_snap.snapshot_id,
                kind=ArtifactKind.AUDIT_LOG_SNAPSHOT,
                signer_id="ctrl-1",
                key_id="k-ctrl",
                private_key_hex=ctrl_priv,
                context=ctx,
                candidate_seq=last_seq,
                call_id=f"c-build-{attempts_done}",
                subject_digest=base_sha,
            )
            emitter = EvidenceEmitter(context=ctx, candidate_seq=last_seq)
            for ref in (r_dec, r_led, r_audit, ref_bef, ref_aft):
                emitter.add_artifact(ref)
            emitter.add_claim(
                case_id="c-live-e2e",
                criterion_id="E2E-01",
                variant_id="LIVE",
                verdict=CriterionVerdict.PASS,
                artifact_ids=[
                    r_dec.artifact_id,
                    r_led.artifact_id,
                    ref_bef.artifact_id,
                    ref_aft.artifact_id,
                ],
            )
            emitter.add_claim(
                case_id="c-live-o02",
                criterion_id="O-02",
                variant_id="LIVE",
                verdict=CriterionVerdict.PASS,
                artifact_ids=[r_audit.artifact_id],
            )
            emitter.add_claim(
                case_id="c-live-s01",
                criterion_id="S-01",
                variant_id="LIVE",
                verdict=CriterionVerdict.PASS,
                artifact_ids=[
                    r_led.artifact_id,
                    ref_bef.artifact_id,
                    ref_aft.artifact_id,
                ],
            )
            oracle_sha = "o" * 64
            verifier = SemanticVerifier(
                verifier_id="ver-1",
                verifier_sha256="v" * 64,
                verifier_private_key_hex=ver_priv,
                trust_policy=tp,
                trust_policy_sha256=trust_sha,
                catalog_sha256=catalog_sha,
                catalog_requirements=[
                    CatalogRequirement(
                        "animation",
                        "c-live-e2e",
                        "E2E-01",
                        "LIVE",
                        E2E01_ORACLE_ID,
                        CORE_ORACLE_VERSION,
                        oracle_sha,
                        frozenset({"LIVE_REMOTE"}),
                    ),
                    CatalogRequirement(
                        "animation",
                        "c-live-o02",
                        "O-02",
                        "LIVE",
                        O02_ORACLE_ID,
                        CORE_ORACLE_VERSION,
                        oracle_sha,
                        frozenset({"LIVE_REMOTE"}),
                    ),
                    CatalogRequirement(
                        "animation",
                        "c-live-s01",
                        "S-01",
                        "LIVE",
                        S01_ORACLE_ID,
                        CORE_ORACLE_VERSION,
                        oracle_sha,
                        frozenset({"LIVE_REMOTE"}),
                    ),
                ],
                bundle_json_schema=bundle_schema,
                acceptance_service=acceptance,
                artifact_store=store,
            )
            rep = verifier.verify(emitter.emit_bytes(), ctx.run_id)
            if isinstance(rep, VerificationReport):
                ver_report = rep

        return LiveRunResult(
            run_id=ctx.run_id,
            passed_all=passed_all,
            attempts=attempts_done,
            verify_returns=final_lifecycle.verify_returns,
            html_path=work_html if work_html.is_file() else None,
            an02_verdict=an02_v,
            an02_reason=an02_r,
            an03_verdict=an03_v,
            an03_findings=an03_f,
            an04_verdict=an04_v,
            an04_reason=an04_r,
            an05_verdict=an05_v,
            an05_reason=an05_r,
            total_prompt_tokens=total_prompt,
            total_completion_tokens=total_comp,
            verification_report=ver_report,
            trust_policy=tp,
            trust_policy_sha256=trust_sha,
            catalog_sha256=catalog_sha,
            verifier_private_key_hex=ver_priv,
        )
