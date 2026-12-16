from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from playwright.sync_api import sync_playwright

from harness7.canonical.file_bytes import raw_bytes_sha256
from harness7.contracts import (
    ArtifactKind,
    ArtifactRef,
    AttestationStatement,
    CriterionVerdict,
    VisualObservation,
)
from harness7.crypto import (
    canonical_json_bytes,
    sha256_hex,
    sign_attestation,
    utc_now_z,
)
from harness7.store import ArtifactStore
from plugins.animation.renderers.canvas2d import csp_sha256_token
from plugins.animation.renderers.threejs import THREE_JS_PINNED_SHA256

_URL_ATTRS = frozenset({"src", "href", "action", "data", "poster"})
_JS_LINE_COMMENT_RE = re.compile(r"(?<!:)//[^\n]*")
_JS_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_EXTERNAL_URL_RE = re.compile(
    r"https?://|(?<![:\w])//[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
_EVAL_RE = re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(", re.IGNORECASE)


def _strip_js_comments(code: str) -> str:
    no_block = _JS_BLOCK_COMMENT_RE.sub("", code)
    return _JS_LINE_COMMENT_RE.sub("", no_block)


def _read_progress_metrics(state: dict[str, Any]) -> tuple[int, float, bool]:
    frame = int(state.get("frameIndex", state.get("frames", 0)))
    t_s = float(state.get("t_s", state.get("time_s", 0.0)))
    playing = bool(state.get("playing", state.get("running", False)))
    return frame, t_s, playing


PLAYWRIGHT_WEBGL_ARGS: list[str] = [
    "--use-gl=angle",
    "--use-angle=swiftshader",
]


@dataclass(frozen=True)
class SecurityScanResult:
    verdict: CriterionVerdict
    findings: tuple[str, ...]


@dataclass(frozen=True)
class VisualVerificationResult:
    verdict: CriterionVerdict
    reason: str
    observation: VisualObservation
    attestation: AttestationStatement
    artifact_ref: ArtifactRef | None
    runtime_samples: tuple[dict[str, Any], ...] = ()


class _SecurityHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.csp_values: list[str] = []
        self.csp_in_head = False
        self.external_script_srcs: list[str] = []
        self.url_attributes: list[tuple[str, str, str]] = []
        self.inline_event_handlers: list[str] = []
        self.inline_scripts: list[str] = []
        self._in_head = False
        self._in_script = False
        self._script_buf: list[str] = []
        self._script_has_src = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "head":
            self._in_head = True

        for attr_name, attr_val in attr_map.items():
            if attr_name.startswith("on"):
                self.inline_event_handlers.append(f"<{tag_l} {attr_name}=...>")
            if attr_name in _URL_ATTRS and attr_val and tag_l != "script":
                self.url_attributes.append((tag_l, attr_name, attr_val))

        if (
            tag_l == "meta"
            and attr_map.get("http-equiv", "").lower() == "content-security-policy"
        ):
            self.csp_values.append(attr_map.get("content", ""))
            if self._in_head:
                self.csp_in_head = True

        if tag_l == "script":
            self._in_script = True
            self._script_buf = []
            src = attr_map.get("src", "")
            self._script_has_src = bool(src)
            if src:
                self.external_script_srcs.append(src)

    def handle_data(self, data: str) -> None:
        if self._in_script and not self._script_has_src:
            self._script_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "head":
            self._in_head = False
        if tag_l == "script" and self._in_script:
            if not self._script_has_src:
                self.inline_scripts.append("".join(self._script_buf))
            self._in_script = False
            self._script_buf = []
            self._script_has_src = False


_INLINE_SCRIPT_RE = re.compile(
    r"<script(?![^>]*\bsrc\s*=)[^>]*>([\s\S]*?)</script>",
    re.IGNORECASE,
)
_CSP_META_RE = re.compile(
    r'<meta\s+[^>]*http-equiv=["\']Content-Security-Policy["\'][^>]*>',
    re.IGNORECASE,
)


def seal_html_csp(html_doc: str) -> str:
    """
    Calcula deterministamente los hashes SHA-256 de los <script> inline y
    actualiza (o inserta en <head>) la meta Content-Security-Policy estricta.
    No elimina CDNs, eval ni manejadores on*; AN-03 los sigue bloqueando.
    """
    hashes = [
        csp_sha256_token(match.group(1))
        for match in _INLINE_SCRIPT_RE.finditer(html_doc)
    ]
    script_src = " ".join(["'self'", *hashes])
    csp = (
        f"default-src 'none'; script-src {script_src}; "
        "style-src 'unsafe-inline'; img-src data: blob:;"
    )
    meta_tag = f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
    if _CSP_META_RE.search(html_doc):
        return _CSP_META_RE.sub(lambda _: meta_tag, html_doc, count=1)
    head_re = re.compile(r"<head[^>]*>", re.IGNORECASE)
    if head_re.search(html_doc):
        return head_re.sub(lambda m: f"{m.group(0)}\n{meta_tag}", html_doc, count=1)
    return f"{meta_tag}\n{html_doc}"


def scan_html_security(
    html_doc: str,
    *,
    base_dir: Path | None = None,
) -> SecurityScanResult:
    """
    Escáner de seguridad HTML/CSP (AN-03):
    Rechaza <script src="http...">, CDNs, eval/new Function, scripts inline sin
    hash SHA-256 autorizado en la CSP y manejadores inline on*.
    Permite ./three.min.js local cuando script-src incluye 'self' y su SHA-256
    coincide con THREE_JS_PINNED_SHA256.
    """
    parser = _SecurityHtmlParser()
    parser.feed(html_doc)

    findings: list[str] = []
    if parser._in_script:
        findings.append("Etiqueta <script> sin cerrar (HTML truncado)")

    script_src_directive = ""
    if not parser.csp_values:
        findings.append("Falta meta Content-Security-Policy estricta")
        csp = ""
    else:
        csp = parser.csp_values[0]
        if not parser.csp_in_head:
            findings.append("Meta Content-Security-Policy debe estar dentro de <head>")
        if "default-src 'none'" not in csp:
            findings.append("CSP debe declarar default-src 'none'")
        if "script-src" in csp:
            script_src_directive = csp.split("script-src", 1)[1].split(";", 1)[0]
        if "'unsafe-eval'" in csp or "'unsafe-inline'" in script_src_directive:
            findings.append("CSP prohíbe 'unsafe-eval' y 'unsafe-inline' en script-src")

    for tag_l, attr_name, attr_val in parser.url_attributes:
        if _EXTERNAL_URL_RE.search(attr_val):
            findings.append(
                f"URL externa prohibida en atributo <{tag_l} {attr_name}={attr_val!r}>"
            )

    for src in parser.external_script_srcs:
        if _EXTERNAL_URL_RE.search(src):
            findings.append(f"Script externo/CDN prohibido: {src!r}")
        elif (
            src in ("./three.min.js", "three.min.js")
            and ".." not in src
            and not src.startswith(("/", "\\"))
            and "'self'" in script_src_directive
        ):
            if base_dir is not None:
                local_three = (base_dir / "three.min.js").resolve()
                if (
                    not local_three.is_file()
                    or sha256_hex(local_three.read_bytes()) != THREE_JS_PINNED_SHA256
                ):
                    findings.append(
                        "Asset local three.min.js ausente o con SHA-256 alterado"
                    )
        else:
            findings.append(f"Script externo no permitido en bundle offline: {src!r}")

    for handler in parser.inline_event_handlers:
        findings.append(f"Manejador inline on* prohibido: {handler}")

    for idx, body in enumerate(parser.inline_scripts):
        token = csp_sha256_token(body)
        if token not in csp:
            findings.append(
                f"Script inline #{idx + 1} carece de hash autorizado en CSP ({token})"
            )
        body_sha = sha256_hex(body.encode("utf-8"))
        if body_sha == THREE_JS_PINNED_SHA256:
            continue
        cleaned_body = _strip_js_comments(body)
        if _EVAL_RE.search(cleaned_body):
            findings.append(f"Uso prohibido de eval/Function en script #{idx + 1}")
        if _EXTERNAL_URL_RE.search(cleaned_body):
            findings.append(f"URL externa detectada en script #{idx + 1}")

    verdict = CriterionVerdict.PASS if not findings else CriterionVerdict.FAIL
    return SecurityScanResult(verdict=verdict, findings=tuple(findings))


def verify_visual_playwright(
    *,
    html_path: Path,
    renderer: Literal["canvas2d", "threejs"],
    viewport_width: int,
    viewport_height: int,
    screenshot_path: Path,
    campaign_id: str,
    run_id: str,
    attempt_id: int,
    candidate_seq: int,
    call_id: str,
    subject_base_digest: str,
    signer_id: str,
    key_id: str,
    private_key_hex: str,
    store: ArtifactStore | None = None,
) -> VisualVerificationResult:
    """
    Oráculo visual real con Playwright Chromium headless (AN-04/AN-05).
    Usa --use-gl=angle --use-angle=swiftshader para WebGL por software.
    """
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    controls_verified: list[str] = []
    csp_violations: list[str] = []
    runtime_samples: list[dict[str, Any]] = []
    progressed = False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=PLAYWRIGHT_WEBGL_ARGS)
        try:
            page = browser.new_page(
                viewport={"width": viewport_width, "height": viewport_height}
            )
            page.set_default_timeout(5000)
            page.on(
                "console",
                lambda msg: (
                    console_errors.append(msg.text) if msg.type == "error" else None
                ),
            )
            page.on("pageerror", lambda err: console_errors.append(str(err)))

            page.goto(html_path.resolve().as_uri(), wait_until="load")
            initial_state: dict[str, Any] | None = page.evaluate(
                "() => window.__HARNESS_SCENE_STATE__ || null"
            )

            page.locator("#btn-play, #play").first.click()
            controls_verified.append("play")
            page.wait_for_timeout(350)

            page.locator("#btn-pause, #pause").first.click()
            controls_verified.append("pause")
            mid_state: dict[str, Any] | None = page.evaluate(
                "() => window.__HARNESS_SCENE_STATE__ || null"
            )
            page.screenshot(path=str(screenshot_path), full_page=False)

            page.locator("#btn-reset, #reset").first.click()
            controls_verified.append("reset")
            reset_state: dict[str, Any] | None = page.evaluate(
                "() => window.__HARNESS_SCENE_STATE__ || null"
            )

            raw_csp = page.evaluate("() => window.__HARNESS_CSP_VIOLATIONS__ || []")
            csp_violations = [str(v) for v in raw_csp]

            raw_samples: Any = page.evaluate(
                "() => window.__HARNESS_SAMPLES__ || "
                "(typeof SAMPLES !== 'undefined' ? SAMPLES : null)"
            )
            if isinstance(raw_samples, list):
                runtime_samples = [s for s in raw_samples if isinstance(s, dict)]

            if (
                isinstance(initial_state, dict)
                and isinstance(mid_state, dict)
                and isinstance(reset_state, dict)
            ):
                init_frame, _, _ = _read_progress_metrics(initial_state)
                mid_frame, mid_t, _ = _read_progress_metrics(mid_state)
                reset_frame, _, reset_playing = _read_progress_metrics(reset_state)

                progressed = (
                    mid_frame > init_frame
                    and mid_t > 0.0
                    and reset_frame == 0
                    and reset_playing is False
                )
            else:
                progressed = False
        finally:
            browser.close()

    shot_sha = raw_bytes_sha256(screenshot_path.read_bytes())
    obs_ts = utc_now_z()
    obs_id = f"vis-{renderer}-{viewport_width}x{viewport_height}-{uuid.uuid4().hex[:8]}"

    obs_without_sig: dict[str, Any] = {
        "schema_version": "1.0.0",
        "observation_id": obs_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "candidate_seq": candidate_seq,
        "renderer": renderer,
        "viewport_width": viewport_width,
        "viewport_height": viewport_height,
        "console_errors": console_errors,
        "csp_violations": csp_violations,
        "controls_verified": controls_verified,
        "state_progression_verified": progressed,
        "screenshot_path": screenshot_path.as_posix(),
        "screenshot_sha256": shot_sha,
        "observed_at": obs_ts,
    }
    obs_sig = sign_attestation(obs_without_sig, private_key_hex)
    observation = VisualObservation.model_validate(
        {**obs_without_sig, "signature_hex": obs_sig}
    )

    raw_bytes = canonical_json_bytes(json.loads(observation.model_dump_json()))
    art_sha = sha256_hex(raw_bytes)
    att_without_sig: dict[str, Any] = {
        "schema_version": "1.0.0",
        "attestation_format": "harness7-attestation/1",
        "artifact_id": obs_id,
        "artifact_kind": ArtifactKind.VISUAL_OBSERVATION.value,
        "artifact_sha256": art_sha,
        "signer_id": signer_id,
        "key_id": key_id,
        "campaign_id": campaign_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "call_id": call_id,
        "candidate_seq": candidate_seq,
        "subject_digest": subject_base_digest,
        "observed_at": obs_ts,
        "signed_at": utc_now_z(),
    }
    att = AttestationStatement.model_validate(
        {
            **att_without_sig,
            "signature_hex": sign_attestation(att_without_sig, private_key_hex),
        }
    )

    ref: ArtifactRef | None = None
    if store is not None:
        key = f"{run_id}/{obs_id}"
        store.write_artifact(key, raw_bytes, att)
        ref = ArtifactRef(
            artifact_id=obs_id,
            kind=ArtifactKind.VISUAL_OBSERVATION,
            store_key=key,
            sha256=art_sha,
            size_bytes=len(raw_bytes),
            media_type="application/json",
            producer_id=signer_id,
        )

    if console_errors or csp_violations or not progressed:
        verdict = CriterionVerdict.FAIL
        reason = (
            f"Fallo visual ({renderer} {viewport_width}x{viewport_height}): "
            f"console_errors={len(console_errors)}, "
            f"csp_violations={len(csp_violations)}, progressed={progressed}"
        )
    else:
        verdict = CriterionVerdict.PASS
        reason = (
            f"Visualización acreditada ({renderer} {viewport_width}x{viewport_height}):"
            " 0 errores consola/CSP, controles y avance verificados"
        )

    return VisualVerificationResult(
        verdict=verdict,
        reason=reason,
        observation=observation,
        attestation=att,
        artifact_ref=ref,
        runtime_samples=tuple(runtime_samples),
    )
