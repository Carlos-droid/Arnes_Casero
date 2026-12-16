from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness7.cli import main as cli_main
from harness7.cli import run_task_spec
from harness7.contracts import (
    DataClass,
    ExecutionMode,
    IntegrityStatus,
    LevelDecision,
    TaskSpec,
)
from harness7.crypto import sha256_hex
from harness7.plugins import PluginError, PluginLoader
from plugins.animation.renderers.canvas2d import render_canvas2d_html
from plugins.animation.schema import SceneSpec

ANIMATION_MANIFEST_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "plugins"
    / "animation"
    / "manifest.json"
)


def test_plugin_loader_pinning_isolation_and_data_class() -> None:
    """Verifica carga por SHA-256, aislamiento application_id y allowed_data_classes."""
    manifest_sha = sha256_hex(ANIMATION_MANIFEST_PATH.read_bytes())
    loader = PluginLoader(pinned_manifest_hashes={"animation": manifest_sha})

    loaded = loader.load(
        ANIMATION_MANIFEST_PATH, expected_data_class=DataClass.INTERNAL
    )
    assert loaded.manifest.plugin_id == "animation"
    assert loaded.manifest.application_id == "animation"
    assert loaded.manifest.can_modify_trust_policy is False
    assert loaded.manifest.can_modify_acceptance_catalog is False
    assert ("animation.render", "1.0.0") in loaded.tool_specs
    assert (
        loaded.tool_specs[("animation.render", "1.0.0")].application_id == "animation"
    )

    # Rechaza DataClass no permitido
    with pytest.raises(PluginError, match="DataClass"):
        loader.load(ANIMATION_MANIFEST_PATH, expected_data_class=DataClass.RESTRICTED)

    # Rechaza SHA-256 alterado
    bad_loader = PluginLoader(pinned_manifest_hashes={"animation": "0" * 64})
    with pytest.raises(PluginError, match="SHA-256"):
        bad_loader.load(ANIMATION_MANIFEST_PATH)

    # Rechaza plugin no fijado
    empty_loader = PluginLoader(pinned_manifest_hashes={})
    with pytest.raises(PluginError, match="no está fijado"):
        empty_loader.load(ANIMATION_MANIFEST_PATH)


def test_an06_cross_profile_core_execution_via_cli(tmp_path: Path) -> None:
    """AN-06: El núcleo CLI ejecuta files-json, sqlite-row y animation sin cambios."""
    manifest_sha = sha256_hex(ANIMATION_MANIFEST_PATH.read_bytes())
    anim_html = render_canvas2d_html(SceneSpec()).html

    # 1. files-json vía run_task_spec
    spec_files = TaskSpec(
        campaign_id="camp-an06-files",
        run_id="run-an06-files",
        task_id="t-files",
        trace_id="tr-files",
        application_id="core-pilot",
        profile_id="files-json",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        target_resource="config.json",
        payload={
            "base_content": '{"v": 1}\n',
            "target_content": '{"v": 2}\n',
            "content_type": "application/json",
        },
    )
    res_files = run_task_spec(spec_files, work_dir=tmp_path / "run_files")
    assert res_files.verification_report.integrity == IntegrityStatus.VALID
    assert res_files.campaign_report.core == LevelDecision.ACCEPTED

    # 2. sqlite-row vía run_task_spec
    spec_sqlite = TaskSpec(
        campaign_id="camp-an06-sqlite",
        run_id="run-an06-sqlite",
        task_id="t-sqlite",
        trace_id="tr-sqlite",
        application_id="core-pilot",
        profile_id="sqlite-row",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        target_resource="app.db",
        payload={"new_name": "Alicia"},
    )
    res_sqlite = run_task_spec(spec_sqlite, work_dir=tmp_path / "run_sqlite")
    assert res_sqlite.verification_report.integrity == IntegrityStatus.VALID
    assert res_sqlite.campaign_report.core == LevelDecision.ACCEPTED

    # 3. animation vía CLI (main) con plugin fijado por SHA-256
    spec_anim = TaskSpec(
        campaign_id="camp-an06-anim",
        run_id="run-an06-anim",
        task_id="t-anim",
        trace_id="tr-anim",
        application_id="animation",
        profile_id="animation",
        data_class=DataClass.INTERNAL,
        mode=ExecutionMode.SCRIPTED,
        target_resource="scene.html",
        payload={
            "base_content": "<!-- empty -->\n",
            "target_content": anim_html,
            "content_type": "text/html",
        },
    )
    spec_path = tmp_path / "task_anim.json"
    spec_path.write_text(spec_anim.model_dump_json(indent=2), encoding="utf-8")

    exit_code = cli_main(
        [
            "--task-spec",
            str(spec_path),
            "--work-dir",
            str(tmp_path / "run_anim"),
            "--plugin-manifest",
            str(ANIMATION_MANIFEST_PATH),
            "--manifest-sha256",
            manifest_sha,
        ]
    )
    assert exit_code == 0
    out_html = tmp_path / "run_anim" / "workspace" / "scene.html"
    assert out_html.is_file()
    assert (
        json.loads(spec_path.read_text(encoding="utf-8"))["profile_id"] == "animation"
    )
