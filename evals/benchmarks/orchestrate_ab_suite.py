from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from harness7.adapters.llm_remote import (
    OpenAICompatibleClient,
    RemoteLLMConfig,
    RemoteLLMError,
    extract_html_document,
)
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
    "(mediante <script src=\"./three.min.js\"></script> local con script-src 'self' "
    "o incrustado inline con su hash SHA-256 en CSP; prohibido cualquier CDN o URL "
    "externa) que simule en unidades SI una pelota cayendo desde height_m=2.0, "
    "restitution=0.65, gravity=9.81 m/s^2, duration_s=6.0. Incluye CSP estricta "
    "(default-src 'none'; script-src 'self' 'sha256-...'; style-src 'unsafe-inline'; "
    "img-src data: blob:;), controles táctiles/ratón #btn-play, #btn-pause y "
    "#btn-reset funcionales en escritorio (1280x720) y móvil (390x844), cero errores "
    'de consola/CSP, trayectoria en `const SAMPLES = [{"t": float, "y": float, '
    '"vy": float, "rest": bool}, ...];` y telemetría actualizada en '
    "window.__HARNESS_SCENE_STATE__ con las claves exactas: "
    '{"frameIndex": int, "t_s": float, "y_m": float, "vy_m_s": float, '
    '"playing": bool, "at_rest": bool}.'
)

DEFAULT_EXTERNAL_COMMANDS: dict[str, list[str]] = {
    "freehand": [
        "freehand",
        "-p",
        "{goal}",
        "--provider",
        "openai-chat",
        "--api-base",
        "{api_base}",
        "--model",
        "{model_bare}",
        "--api-key-env",
        "{api_key_env}",
    ],
    "harness2": ["harness2", "run", "--goal", "{goal}", "--cwd", "{workspace}"],
    "mini-swe-agent": [
        "mini",
        "--task",
        "{goal}",
        "--model",
        "{model}",
        "--yolo",
        "--exit-immediately",
    ],
}

_SAMPLES_RE = re.compile(r"const\s+SAMPLES\s*=\s*(\[[\s\S]*?\]);")


@dataclass(frozen=True)
class ArmEvaluation:
    arm: str
    status: str
    duration_s: float
    evaluation_s: float = 0.0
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


def _extract_physics_from_html(
    html_text: str,
    scene: SceneSpec,
) -> PhysicsOracleResult:
    """Extrae muestras embebidas en el HTML y las evalúa con el oráculo AN-02."""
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
        samples.append(
            TrajectorySample(
                t_s=float(item["t"]),
                y_m=float(item["y"]),
                vy_m_s=float(item["vy"]),
                at_rest=bool(item.get("rest", False)),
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
    Crea 4 workspaces aislados (por defecto en /tmp fuera del repositorio para
    evitar fuga de oráculos) y copia three.min.js verificado en cada uno.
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
        Path(tempfile.mkdtemp(prefix="arnes7_bench_")).resolve()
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
) -> tuple[str, Path | None, str]:
    manifest_sha = sha256_hex(ANIMATION_MANIFEST_PATH.read_bytes())

    if arnes7_mode == "live":
        client = OpenAICompatibleClient(
            RemoteLLMConfig(
                model=model,
                api_base=api_base,
                api_key_env=api_key_env,
                timeout_seconds=timeout_seconds,
            )
        )
        try:
            resp = client.complete(
                system_prompt=(
                    "Devuelve únicamente el documento HTML completo para "
                    "bouncing_ball.html cumpliendo exactamente el enunciado."
                ),
                user_prompt=goal,
                data_class=DataClass.INTERNAL,
            )
            target_html = extract_html_document(resp.content)
        except RemoteLLMError as exc:
            return ("FAILED_LIVE_LLM", None, str(exc))
        exec_mode = ExecutionMode.LIVE_REMOTE
        mode_note = f"LIVE_REMOTE ({resp.model}) via harness7.cli"
    else:
        target_html = render_threejs_html(scene).html
        exec_mode = ExecutionMode.SCRIPTED
        mode_note = "CORE ACCEPTED via harness7.cli"

    spec = TaskSpec(
        campaign_id="camp-bench-arnes7",
        run_id="run-bench-arnes7",
        task_id="task-bench-bouncing-ball",
        trace_id="trace-bench-arnes7",
        application_id="animation",
        profile_id="animation",
        data_class=DataClass.INTERNAL,
        mode=exec_mode,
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
    return "EXECUTED", dest_html, mode_note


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
    goal: str,
    command_template: list[str],
    timeout_seconds: float,
    model: str,
    api_base: str,
    api_key_env: str,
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

    model_bare = model.split("/", 1)[1] if "/" in model else model
    cmd = [
        arg.format(
            goal=goal,
            workspace=str(workspace),
            model=model,
            model_bare=model_bare,
            api_base=api_base,
            api_key_env=api_key_env,
        )
        for arg in [resolved_bin, *command_template[1:]]
    ]
    proc_env = dict(os.environ)
    if arm == "mini-swe-agent":
        proc_env.setdefault("MSWEA_CONFIGURED", "true")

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
                "TIMEOUT_PARTIAL",
                existing_html,
                f"Timeout tras {timeout_seconds}s; artefacto parcial evaluado",
            )
        return ("TIMEOUT", None, f"Timeout tras {timeout_seconds}s")

    if not existing_html.is_file():
        return (
            "NO_OUTPUT",
            None,
            f"Proceso terminó (rc={proc.returncode}) sin generar bouncing_ball.html",
        )
    return ("EXECUTED", existing_html, f"rc={proc.returncode}")


def evaluate_arm_html(
    *,
    arm: str,
    status: str,
    duration_s: float,
    html_path: Path | None,
    notes: str,
    scene: SceneSpec,
    output_dir: Path,
    obs_priv: str,
    store: ArtifactStore,
) -> ArmEvaluation:
    """Evalúa bouncing_ball.html con los oráculos reales AN-02..AN-05."""
    if html_path is None or not html_path.is_file():
        return ArmEvaluation(
            arm=arm,
            status=status,
            duration_s=round(duration_s, 3),
            evaluation_s=0.0,
            notes=notes,
        )

    t_eval_start = time.monotonic()
    # Copia artefacto al directorio de salida para trazabilidad
    archived_dir = output_dir / "workspaces" / arm
    archived_dir.mkdir(parents=True, exist_ok=True)
    archived_html = archived_dir / "bouncing_ball.html"
    if html_path.resolve() != archived_html.resolve():
        shutil.copy2(html_path, archived_html)
    src_three = html_path.parent / "three.min.js"
    if src_three.is_file():
        dst_three = archived_dir / "three.min.js"
        if src_three.resolve() != dst_three.resolve():
            shutil.copy2(src_three, dst_three)

    html_text = archived_html.read_text(encoding="utf-8")
    base_sha = raw_bytes_sha256(archived_html.read_bytes())

    # AN-02: Física SI
    an02 = _extract_physics_from_html(html_text, scene)

    # AN-03: Seguridad HTML / CSP (con verificación de ./three.min.js local)
    an03 = scan_html_security(html_text, base_dir=archived_html.parent)

    # AN-04 (1280x720) y AN-05 (390x844): Playwright real
    shots_dir = output_dir / "screenshots" / arm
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
    except Exception as exc:
        an04_verdict = CriterionVerdict.FAIL.value
        an04_reason = f"Playwright desktop error: {exc}"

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
        duration_s=round(duration_s, 3),
        evaluation_s=round(eval_elapsed, 3),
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
        "AN-04 (1280x720) | AN-05 (390x844) | Gen (s) | Eval (s) | Notas |",
        "|---|---|---|---|---|---|---:|---:|---|",
    ]
    for a in report.arms:
        lines.append(
            f"| `{a.arm}` | `{a.status}` | `{a.an02_verdict}` | `{a.an03_verdict}` | "
            f"`{a.an04_desktop_verdict}` | `{a.an05_mobile_verdict}` | "
            f"{a.duration_s:.3f} | {a.evaluation_s:.3f} | {a.notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_benchmark_suite(
    *,
    output_dir: Path,
    goal: str = DEFAULT_GOAL,
    timeout_seconds: float = 120.0,
    model: str = "deepseek/deepseek-chat",
    api_base: str = "https://api.deepseek.com/v1",
    api_key_env: str = "DEEPSEEK_API_KEY",
    arnes7_mode: Literal["scripted", "live"] = "scripted",
    external_commands: dict[str, list[str]] | None = None,
    preseeded_html: dict[str, str] | None = None,
) -> BenchmarkReport:
    """Orquesta la suite comparativa A/B/C/D en workspaces aislados."""
    output_dir.mkdir(parents=True, exist_ok=True)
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
    cmds = dict(DEFAULT_EXTERNAL_COMMANDS)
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
                api_base=api_base,
                api_key_env=api_key_env,
                timeout_seconds=timeout_seconds,
            )
        else:
            status, html_path, notes = _run_external_arm(
                arm=arm,
                workspace=workspaces[arm],
                goal=goal,
                command_template=cmds[arm],
                timeout_seconds=timeout_seconds,
                model=model,
                api_base=api_base,
                api_key_env=api_key_env,
            )
        elapsed = time.monotonic() - t0
        ev = evaluate_arm_html(
            arm=arm,
            status=status,
            duration_s=elapsed,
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


def main(argv: list[str] | None = None) -> int:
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
        default="https://api.deepseek.com/v1",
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
    parser.add_argument(
        "--strict-exit",
        action="store_true",
        help="Devuelve exit 1 si algún brazo ejecutado no acredita los 4 criterios.",
    )
    args = parser.parse_args(argv)

    report = run_benchmark_suite(
        output_dir=args.output_dir,
        timeout_seconds=args.timeout_seconds,
        model=args.model,
        api_base=args.api_base,
        api_key_env=args.api_key_env,
        arnes7_mode=args.arnes7_mode,
    )
    print(f"Benchmark completado. Informe: {args.output_dir / 'benchmark_report.json'}")

    def _arm_all_pass(a: ArmEvaluation) -> bool:
        return (
            a.an02_verdict == "PASS"
            and a.an03_verdict == "PASS"
            and a.an04_desktop_verdict == "PASS"
            and a.an05_mobile_verdict == "PASS"
        )

    if args.strict_exit:
        executed_arms = [a for a in report.arms if a.status != "SKIPPED_NOT_INSTALLED"]
        return (
            0 if executed_arms and all(_arm_all_pass(a) for a in executed_arms) else 1
        )

    arnes = next(a for a in report.arms if a.arm == "arnes7")
    return 0 if _arm_all_pass(arnes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
