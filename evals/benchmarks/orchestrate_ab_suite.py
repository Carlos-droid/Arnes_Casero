from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from harness7.adapters.llm_remote import RemoteLLMConfig
from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.cli import run_task_spec
from harness7.contracts import (
    CriterionVerdict,
    DataClass,
    ExecutionMode,
    IntegrityStatus,
    LevelDecision,
    TaskSpec,
)
from harness7.crypto import (
    generate_ed25519_keypair_hex,
    sha256_hex,
    utc_now_z,
)
from harness7.store import ArtifactStore
from plugins.animation.live_runner import (
    LiveAnimationRunner,
    evaluate_html_samples_an02,
)
from plugins.animation.oracles import (
    scan_html_security,
    verify_visual_playwright,
)
from plugins.animation.physics import (
    PhysicsOracleResult,
    PhysicsSimulationResult,
    TrajectorySample,
    evaluate_an02,
)
from plugins.animation.renderers.threejs import (
    THREE_JS_ASSET_PATH,
    THREE_JS_PINNED_SHA256,
    render_threejs_html,
)
from plugins.animation.schema import AnimationBrief, SceneSpec

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ANIMATION_MANIFEST_PATH = REPO_ROOT / "plugins" / "animation" / "manifest.json"

ARM_NAMES: tuple[str, ...] = (
    "arnes7",
    "freehand",
    "harness2",
    "mini-swe-agent",
)

DEFAULT_GOAL = (
    "Genera un archivo bouncing_ball.html autocontenido usando Three.js offline "
    'mediante <script src="./three.min.js"></script> local (prohibido cualquier '
    "CDN o URL externa) que simule en unidades SI una pelota cayendo desde "
    "height_m=2.0 (altura libre de la base sobre el suelo, reposo en y=0.0), "
    "restitution=0.65, gravity=9.81 m/s^2, duration_s=6.0. Incluye CSP estricta "
    "dentro de <head> (default-src 'none'; script-src 'self' 'sha256-...'; "
    "style-src 'unsafe-inline'; img-src data: blob:;), botones táctiles/ratón "
    "#play, #pause y #reset funcionales en escritorio (1280x720) y móvil "
    "(390x844) donde #reset reinicia a frameIndex=0, t_s=0 y playing=false (en "
    "pausa), cero errores de consola/CSP, trayectoria en `const SAMPLES = [...]` "
    "(calculada en bucle JS o literal y expuesta en `window.__HARNESS_SAMPLES__` "
    'con objetos {"t_s": float, "y_m": float, "vy_mps": float} durante 6.0 s) '
    "y telemetría actualizada en `window.__HARNESS_SCENE_STATE__ = "
    "{ frameIndex, t_s, playing, height_m, velocity_mps, bounces }`."
)

_SAMPLES_RE = re.compile(r"const\s+SAMPLES\s*=\s*(\[[\s\S]*?\]);")


@dataclass(frozen=True)
class ArmEvaluation:
    arm: str
    status: str
    generation_seconds: float
    evaluation_seconds: float = 0.0
    html_path: str | None = None
    an02_verdict: str = "SKIPPED"
    an02_reason: str = ""
    an03_verdict: str = "SKIPPED"
    an03_findings: list[str] = field(default_factory=list)
    an04_desktop_verdict: str = "SKIPPED"
    an04_reason: str = ""
    an05_mobile_verdict: str = "SKIPPED"
    an05_reason: str = ""
    notes: str = ""


@dataclass(frozen=True)
class BenchmarkReport:
    schema_version: str
    generated_at: str
    goal: str
    model: str
    arnes7_mode: str
    arms: list[ArmEvaluation]


def _can_use_linux_netns() -> bool:
    """Comprueba en Linux si unshare --net --map-root-user funciona."""
    if not sys.platform.startswith("linux"):
        return False
    unshare_bin = shutil.which("unshare")
    if unshare_bin is None:
        return False
    try:
        probe = subprocess.run(
            [unshare_bin, "--net", "--map-root-user", "true"],
            capture_output=True,
            timeout=5.0,
            check=False,
        )
        return probe.returncode == 0
    except OSError:
        return False


def _extract_physics_from_html(
    html_text: str,
    scene: SceneSpec,
) -> PhysicsOracleResult:
    """Extrae SAMPLES ({t_s, y_m, vy_mps} o {t, y, vy, rest}) y evalúa AN-02."""
    match = _SAMPLES_RE.search(html_text)
    if match is None:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="No se encontró la trayectoria SAMPLES en el HTML para AN-02",
            max_energy_ratio_error=1.0,
            impact_count=0,
            ended_at_rest=False,
        )

    try:
        raw_samples = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.FAIL,
            reason=f"SAMPLES JSON inválido en HTML: {exc}",
            max_energy_ratio_error=1.0,
            impact_count=0,
            ended_at_rest=False,
        )

    if not isinstance(raw_samples, list) or not raw_samples:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="SAMPLES vacío en HTML",
            max_energy_ratio_error=1.0,
            impact_count=0,
            ended_at_rest=False,
        )

    samples: list[TrajectorySample] = []
    for item in raw_samples:
        t_val = float(item["t_s"] if "t_s" in item else item["t"])
        y_val = float(item["y_m"] if "y_m" in item else item["y"])
        vy_val = float(item["vy_mps"] if "vy_mps" in item else item["vy"])
        rest_val = bool(
            item["rest"]
            if "rest" in item
            else (abs(y_val) <= 1e-3 and abs(vy_val) < 0.05)
        )
        samples.append(
            TrajectorySample(
                t_s=t_val,
                y_m=y_val,
                vy_m_s=vy_val,
                at_rest=rest_val,
            )
        )

    # Reconstruye impactos y picos exactos (energía específica y + vy^2 / 2g)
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


def prepare_workspaces(
    output_dir: Path,
    *,
    three_asset_path: Path = THREE_JS_ASSET_PATH,
    isolate_outside_repo: bool = True,
) -> dict[str, Path]:
    """
    Crea 4 workspaces aislados en tempfile.mkdtemp(prefix="harness7_ab_")
    fuera del repositorio con únicamente three.min.js verificado por SHA-256.
    """
    if not three_asset_path.is_file():
        raise FileNotFoundError(f"Asset Three.js ausente: {three_asset_path}")
    actual_sha = sha256_hex(three_asset_path.read_bytes())
    if actual_sha != THREE_JS_PINNED_SHA256:
        raise ValueError(
            f"SHA-256 de three.min.js inválido: esperado {THREE_JS_PINNED_SHA256}, "
            f"obtenido {actual_sha}"
        )

    base_parent = (
        Path(tempfile.mkdtemp(prefix="harness7_ab_")).resolve()
        if isolate_outside_repo
        else (output_dir / "workspaces").resolve()
    )
    workspaces: dict[str, Path] = {}
    for arm in ARM_NAMES:
        ws = (base_parent / arm).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        shutil.copy2(three_asset_path, ws / "three.min.js")
        workspaces[arm] = ws
    return workspaces


def _build_external_commands(
    *,
    goal: str,
    model: str,
    api_base: str,
    api_key_env: str,
    freehand_bin: str,
    miniswe_bin: str,
    harness2_bin: str,
) -> dict[str, list[str]]:
    model_bare = model.split("/")[-1]
    return {
        "freehand": [
            freehand_bin,
            "-p",
            goal,
            "--provider",
            "openai-chat",
            "--api-base",
            api_base,
            "--model",
            model_bare,
            "--api-key-env",
            api_key_env,
        ],
        "harness2": [harness2_bin, "run", "--goal", goal, "--cwd", "{workspace}"],
        "mini-swe-agent": [
            miniswe_bin,
            "--task",
            goal,
            "--model",
            model,
            "--yolo",
            "--exit-immediately",
        ],
    }


def _run_arnes7_arm(
    *,
    workspace: Path,
    output_dir: Path,
    scene: SceneSpec,
    goal: str,
    arnes7_mode: Literal["scripted", "live"],
    model: str,
    api_base: str,
    api_key_env: str,
    timeout_seconds: float,
    max_live_attempts: int = 3,
) -> tuple[str, Path | None, str]:
    manifest_sha = sha256_hex(ANIMATION_MANIFEST_PATH.read_bytes())
    use_netns = _can_use_linux_netns()

    if arnes7_mode == "live":
        runner = LiveAnimationRunner(
            llm_config=RemoteLLMConfig(
                model=model,
                api_base=api_base,
                api_key_env=api_key_env,
                timeout_seconds=timeout_seconds,
            ),
            plugin_manifest_path=ANIMATION_MANIFEST_PATH,
            pinned_manifest_sha256=manifest_sha,
            max_attempts=max_live_attempts,
            require_network_namespace=use_netns,
        )
        live_res = runner.run(
            campaign_id="camp-bench-arnes7-live",
            run_id="run-bench-arnes7-live",
            goal=goal,
            work_dir=output_dir / "arnes7_live_runtime",
        )
        if live_res.html_path is None or not live_res.html_path.is_file():
            return (
                "FAILED_LIVE_LOOP",
                None,
                f"LIVE_REMOTE ({model}) sin artefacto "
                f"tras {live_res.attempts} intentos",
            )
        dest_html = workspace / "bouncing_ball.html"
        shutil.copy2(live_res.html_path, dest_html)
        note = (
            f"LIVE_REMOTE closed-loop ({model}, attempts={live_res.attempts}, "
            f"returns={live_res.verify_returns}, passed={live_res.passed_all})"
        )
        return ("EXECUTED", dest_html, note)

    target_html = render_threejs_html(scene).html
    spec = TaskSpec(
        campaign_id="camp-bench-arnes7",
        run_id="run-bench-arnes7",
        task_id="task-bench-bouncing-ball",
        trace_id="trace-bench-arnes7",
        application_id="animation",
        profile_id="animation",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        target_resource="bouncing_ball.html",
        payload={
            "base_content": "<!-- benchmark base -->\n",
            "target_content": target_html,
            "content_type": "text/html",
        },
    )
    cli_res = run_task_spec(
        spec,
        work_dir=output_dir / "arnes7_runtime",
        plugin_manifest_path=ANIMATION_MANIFEST_PATH,
        pinned_manifest_hashes={"animation": manifest_sha},
        require_network_namespace=use_netns,
    )
    if (
        cli_res.verification_report.integrity != IntegrityStatus.VALID
        or cli_res.campaign_report.core != LevelDecision.ACCEPTED
    ):
        return (
            "FAILED_CORE",
            None,
            f"integrity={cli_res.verification_report.integrity.value}, "
            f"core={cli_res.campaign_report.core.value}",
        )

    dest_html = workspace / "bouncing_ball.html"
    shutil.copy2(cli_res.output_resource, dest_html)
    return "EXECUTED", dest_html, "CORE ACCEPTED via harness7.cli"


def _resolve_external_binary(arm: str, primary_bin: str) -> str | None:
    resolved = shutil.which(primary_bin)
    if resolved is not None:
        return resolved
    if arm == "mini-swe-agent" and primary_bin == "mini":
        return shutil.which("mini-swe-agent")
    return None


def _run_external_arm(
    *,
    arm: str,
    workspace: Path,
    command_template: list[str],
    timeout_seconds: float,
) -> tuple[str, Path | None, str]:
    existing_html = workspace / "bouncing_ball.html"
    binary = command_template[0]
    resolved_bin = _resolve_external_binary(arm, binary)
    if resolved_bin is None:
        if existing_html.is_file():
            return (
                "EVALUATED_PREEXISTING",
                existing_html,
                f"Binario {binary!r} no instalado; evaluando candidato preexistente",
            )
        return (
            "SKIPPED_NOT_INSTALLED",
            None,
            f"Binario externo {binary!r} no instalado en PATH",
        )

    cmd = [
        arg.replace("{workspace}", str(workspace))
        for arg in [resolved_bin, *command_template[1:]]
    ]
    proc_env = dict(os.environ)
    if arm == "mini-swe-agent":
        proc_env["MSWEA_CONFIGURED"] = "true"

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workspace),
            env=proc_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        if existing_html.is_file():
            return (
                "TIMEOUT_WITH_ARTIFACT",
                existing_html,
                f"Timeout tras {timeout_seconds}s; artefacto evaluado",
            )
        return ("TIMEOUT", None, f"Timeout tras {timeout_seconds}s")

    if not existing_html.is_file():
        return (
            "NO_OUTPUT",
            None,
            f"Proceso terminó (rc={proc.returncode}) sin generar bouncing_ball.html",
        )
    return ("EXECUTED", existing_html, f"rc={proc.returncode}")


def _archive_workspace(src_workspace: Path, dst_workspace: Path) -> None:
    if src_workspace.resolve() == dst_workspace.resolve():
        return
    if dst_workspace.exists():
        shutil.rmtree(dst_workspace)
    shutil.copytree(src_workspace, dst_workspace)


def evaluate_arm_html(
    *,
    arm: str,
    status: str,
    generation_seconds: float,
    workspace: Path,
    html_path: Path | None,
    notes: str,
    scene: SceneSpec,
    output_dir: Path,
    obs_priv: str,
    store: ArtifactStore,
) -> ArmEvaluation:
    """Archiva el workspace y evalúa bouncing_ball.html con AN-02..AN-05."""
    archived_ws = output_dir / "workspaces" / arm
    _archive_workspace(workspace, archived_ws)

    if html_path is None or not html_path.is_file():
        return ArmEvaluation(
            arm=arm,
            status=status,
            generation_seconds=round(generation_seconds, 3),
            evaluation_seconds=0.0,
            notes=notes,
        )

    archived_html = archived_ws / html_path.name
    t_eval_start = time.monotonic()

    html_text = archived_html.read_text(encoding="utf-8")
    base_sha = raw_bytes_sha256(archived_html.read_bytes())

    # AN-03: Seguridad HTML / CSP (con verificación de ./three.min.js local)
    an03 = scan_html_security(html_text, base_dir=archived_html.parent)

    # AN-04 (1280x720) y AN-05 (390x844): Playwright real
    shots_dir = output_dir / "screenshots" / arm
    captured_samples: tuple[dict[str, Any], ...] = ()
    try:
        an04_res = verify_visual_playwright(
            html_path=archived_html,
            renderer="threejs",
            viewport_width=1280,
            viewport_height=720,
            screenshot_path=shots_dir / "desktop_1280x720.png",
            campaign_id="camp-benchmark",
            run_id=f"bench-{arm}",
            attempt_id=1,
            candidate_seq=1,
            call_id="c-an04",
            subject_base_digest=base_sha,
            signer_id="obs-bench",
            key_id="k-obs-bench",
            private_key_hex=obs_priv,
            store=store,
        )
        an04_verdict = an04_res.verdict.value
        an04_reason = an04_res.reason
        captured_samples = an04_res.runtime_samples
    except Exception as exc:
        an04_verdict = CriterionVerdict.FAIL.value
        an04_reason = f"Playwright desktop error: {exc}"

    # AN-02: Física SI (literal SAMPLES o muestras capturadas en runtime)
    an02 = evaluate_html_samples_an02(
        html_text, scene, runtime_samples=captured_samples
    )

    try:
        an05_res = verify_visual_playwright(
            html_path=archived_html,
            renderer="threejs",
            viewport_width=390,
            viewport_height=844,
            screenshot_path=shots_dir / "mobile_390x844.png",
            campaign_id="camp-benchmark",
            run_id=f"bench-{arm}",
            attempt_id=1,
            candidate_seq=1,
            call_id="c-an05",
            subject_base_digest=base_sha,
            signer_id="obs-bench",
            key_id="k-obs-bench",
            private_key_hex=obs_priv,
            store=store,
        )
        an05_verdict = an05_res.verdict.value
        an05_reason = an05_res.reason
    except Exception as exc:
        an05_verdict = CriterionVerdict.FAIL.value
        an05_reason = f"Playwright mobile error: {exc}"

    eval_elapsed = time.monotonic() - t_eval_start
    return ArmEvaluation(
        arm=arm,
        status=status,
        generation_seconds=round(generation_seconds, 3),
        evaluation_seconds=round(eval_elapsed, 3),
        html_path=archived_html.as_posix(),
        an02_verdict=an02.verdict.value,
        an02_reason=an02.reason,
        an03_verdict=an03.verdict.value,
        an03_findings=list(an03.findings),
        an04_desktop_verdict=an04_verdict,
        an04_reason=an04_reason,
        an05_mobile_verdict=an05_verdict,
        an05_reason=an05_reason,
        notes=notes,
    )


def _render_markdown_summary(report: BenchmarkReport) -> str:
    lines: list[str] = [
        "# Comparativa Final — Benchmark A/B/C/D (Arnés 7.1.5)",
        "",
        f"- **Generado:** `{report.generated_at}`",
        f"- **Modelo:** `{report.model}` | **Modo Arnés 7:** `{report.arnes7_mode}`",
        f"- **Objetivo común:** {report.goal}",
        "",
        "| Brazo | Estado | AN-02 (Física SI) | AN-03 (HTML/CSP) | "
        "AN-04 (1280x720) | AN-05 (390x844) | generation_seconds | "
        "evaluation_seconds | Notas |",
        "|---|---|---|---|---|---|---:|---:|---|",
    ]
    for a in report.arms:
        lines.append(
            f"| `{a.arm}` | `{a.status}` | `{a.an02_verdict}` | `{a.an03_verdict}` | "
            f"`{a.an04_desktop_verdict}` | `{a.an05_mobile_verdict}` | "
            f"{a.generation_seconds:.3f} | {a.evaluation_seconds:.3f} | {a.notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_benchmark_suite(
    *,
    output_dir: Path,
    goal: str = DEFAULT_GOAL,
    timeout_seconds: float = 120.0,
    model: str = "deepseek/deepseek-chat",
    api_base: str | None = None,
    api_key_env: str = "DEEPSEEK_API_KEY",
    arnes7_mode: Literal["scripted", "live"] = "scripted",
    freehand_bin: str = "freehand",
    miniswe_bin: str = "mini",
    harness2_bin: str = "harness2",
    external_commands: dict[str, list[str]] | None = None,
    preseeded_html: dict[str, str] | None = None,
) -> BenchmarkReport:
    """Orquesta la suite comparativa A/B/C/D en workspaces aislados."""
    output_dir.mkdir(parents=True, exist_ok=True)
    effective_api_base: str = (
        api_base or os.getenv("OPENAI_API_BASE") or "https://api.deepseek.com/v1"
    )
    workspaces = prepare_workspaces(output_dir, isolate_outside_repo=True)

    if preseeded_html:
        for arm_name, html_content in preseeded_html.items():
            if arm_name in workspaces:
                (workspaces[arm_name] / "bouncing_ball.html").write_text(
                    html_content, encoding="utf-8"
                )

    scene = SceneSpec(
        brief=AnimationBrief(
            height_m=2.0,
            restitution=0.65,
            gravity=9.81,
            duration_s=6.0,
            dt_s=1.0 / 120.0,
            seed=42,
        )
    )
    obs_priv, _ = generate_ed25519_keypair_hex()
    store = ArtifactStore(output_dir / "artifacts")
    cmds = _build_external_commands(
        goal=goal,
        model=model,
        api_base=effective_api_base,
        api_key_env=api_key_env,
        freehand_bin=freehand_bin,
        miniswe_bin=miniswe_bin,
        harness2_bin=harness2_bin,
    )
    if external_commands:
        cmds.update(external_commands)

    evaluations: list[ArmEvaluation] = []
    for arm in ARM_NAMES:
        t0 = time.monotonic()
        if arm == "arnes7":
            status, html_path, notes = _run_arnes7_arm(
                workspace=workspaces[arm],
                output_dir=output_dir,
                scene=scene,
                goal=goal,
                arnes7_mode=arnes7_mode,
                model=model,
                api_base=effective_api_base,
                api_key_env=api_key_env,
                timeout_seconds=timeout_seconds,
            )
        else:
            status, html_path, notes = _run_external_arm(
                arm=arm,
                workspace=workspaces[arm],
                command_template=cmds[arm],
                timeout_seconds=timeout_seconds,
            )
        gen_elapsed = time.monotonic() - t0
        ev = evaluate_arm_html(
            arm=arm,
            status=status,
            generation_seconds=gen_elapsed,
            workspace=workspaces[arm],
            html_path=html_path,
            notes=notes,
            scene=scene,
            output_dir=output_dir,
            obs_priv=obs_priv,
            store=store,
        )
        evaluations.append(ev)

    report = BenchmarkReport(
        schema_version="2.0.0",
        generated_at=utc_now_z(),
        goal=goal,
        model=model,
        arnes7_mode=arnes7_mode,
        arms=evaluations,
    )
    report_dict: dict[str, Any] = {
        "schema_version": report.schema_version,
        "generated_at": report.generated_at,
        "goal": report.goal,
        "model": report.model,
        "arnes7_mode": report.arnes7_mode,
        "arms": [asdict(a) for a in report.arms],
    }
    (output_dir / "benchmark_report.json").write_text(
        json.dumps(report_dict, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "COMPARATIVA_FINAL.md").write_text(
        _render_markdown_summary(report),
        encoding="utf-8",
    )
    return report


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Orquestador de benchmark comparativo A/B/C/D (Arnés 7.1.5)"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evals/benchmarks/out"),
    )
    parser.add_argument(
        "--timeout-seconds",
        "--timeout",
        dest="timeout_seconds",
        type=float,
        default=120.0,
    )
    parser.add_argument(
        "--model",
        type=str,
        default="deepseek/deepseek-chat",
    )
    parser.add_argument(
        "--api-base",
        type=str,
        default=None,
    )
    parser.add_argument(
        "--api-key-env",
        type=str,
        default="DEEPSEEK_API_KEY",
    )
    parser.add_argument(
        "--arnes7-mode",
        choices=("scripted", "live"),
        default="scripted",
    )
    parser.add_argument("--freehand-bin", type=str, default="freehand")
    parser.add_argument("--miniswe-bin", type=str, default="mini")
    parser.add_argument("--harness2-bin", type=str, default="harness2")
    parser.add_argument(
        "--strict-all-arms",
        "--strict-exit",
        dest="strict_all_arms",
        action="store_true",
        help="Devuelve exit 1 si algún brazo ejecutado no acredita los 4 criterios.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    report = run_benchmark_suite(
        output_dir=args.output_dir,
        timeout_seconds=args.timeout_seconds,
        model=args.model,
        api_base=args.api_base,
        api_key_env=args.api_key_env,
        arnes7_mode=args.arnes7_mode,
        freehand_bin=args.freehand_bin,
        miniswe_bin=args.miniswe_bin,
        harness2_bin=args.harness2_bin,
    )
    print(f"Benchmark completado. Informe: {args.output_dir / 'benchmark_report.json'}")

    def _arm_all_pass(a: ArmEvaluation) -> bool:
        return (
            a.an02_verdict == "PASS"
            and a.an03_verdict == "PASS"
            and a.an04_desktop_verdict == "PASS"
            and a.an05_mobile_verdict == "PASS"
        )

    if args.strict_all_arms:
        executed_arms = [a for a in report.arms if a.status != "SKIPPED_NOT_INSTALLED"]
        return (
            0 if executed_arms and all(_arm_all_pass(a) for a in executed_arms) else 1
        )

    arnes = next(a for a in report.arms if a.arm == "arnes7")
    return 0 if _arm_all_pass(arnes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
