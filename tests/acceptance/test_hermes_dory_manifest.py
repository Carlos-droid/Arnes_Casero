from __future__ import annotations

from pathlib import Path

import pytest

from harness7.contracts import DataClass
from harness7.crypto import sha256_hex
from harness7.plugins import PluginError, PluginLoader

MANIFEST_PATH = (
    Path(__file__).resolve().parents[2] / "plugins" / "hermes_dory" / "manifest.json"
)


def test_hermes_dory_manifest_loads_with_runtime_sha_and_enforces_pinning() -> None:
    actual_sha = sha256_hex(MANIFEST_PATH.read_bytes())
    loaded = PluginLoader(pinned_manifest_hashes={"hermes_dory": actual_sha}).load(
        MANIFEST_PATH, expected_data_class=DataClass.INTERNAL
    )

    assert loaded.manifest.plugin_id == "hermes_dory"
    assert ("hermes_dory.execute_pilot", "1.0.0") in loaded.tool_specs
    assert ("hermes_dory.validate", "1.0.0") in loaded.tool_specs
    assert loaded.manifest.can_modify_trust_policy is False
    assert loaded.manifest.can_modify_acceptance_catalog is False

    with pytest.raises(PluginError, match="alterado"):
        PluginLoader(pinned_manifest_hashes={"hermes_dory": "0" * 64}).load(
            MANIFEST_PATH
        )

    with pytest.raises(PluginError, match="no está fijado"):
        PluginLoader(pinned_manifest_hashes={}).load(MANIFEST_PATH)

    with pytest.raises(PluginError, match="DataClass"):
        PluginLoader(pinned_manifest_hashes={"hermes_dory": actual_sha}).load(
            MANIFEST_PATH, expected_data_class=DataClass.CONFIDENTIAL
        )

