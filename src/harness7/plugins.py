from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from harness7.contracts import DataClass, PluginManifest
from harness7.crypto import CryptoError, sha256_hex, strict_json_loads
from harness7.policy import PhaseName, ToolSpec


class PluginError(ValueError):
    """Error de validación, integridad SHA-256 o aislamiento de plugin."""


@dataclass(frozen=True)
class LoadedPlugin:
    """Plugin verificado y listo para registrarse en PolicyEngine."""

    manifest: PluginManifest
    manifest_path: Path
    manifest_sha256: str
    tool_specs: dict[tuple[str, str], ToolSpec]


class PluginLoader:
    """
    Cargador seguro de plugins (Regla 4):
    - Verifica la huella SHA-256 del manifest.json contra configuración protegida.
    - Verifica las huellas SHA-256 de todos los assets declarados localmente.
    - Valida allowed_data_classes y aísla cada ToolSpec por application_id.
    - Impide que un plugin modifique TrustPolicy o AcceptanceCatalog.
    """

    def __init__(self, *, pinned_manifest_hashes: dict[str, str]) -> None:
        self._pinned = dict(pinned_manifest_hashes)

    def load(
        self,
        manifest_path: Path,
        *,
        expected_data_class: DataClass | None = None,
    ) -> LoadedPlugin:
        if not manifest_path.is_file():
            raise PluginError(f"Manifiesto de plugin no encontrado: {manifest_path}")

        raw_bytes = manifest_path.read_bytes()
        actual_sha = sha256_hex(raw_bytes)

        try:
            raw_obj = strict_json_loads(raw_bytes)
            manifest = PluginManifest.model_validate(raw_obj)
        except (UnicodeDecodeError, CryptoError, ValidationError, ValueError) as exc:
            raise PluginError(f"Manifiesto de plugin inválido: {exc}") from exc

        expected_sha = self._pinned.get(manifest.plugin_id)
        if expected_sha is None:
            raise PluginError(
                f"Plugin {manifest.plugin_id!r} no está fijado en configuración"
            )
        if actual_sha != expected_sha:
            raise PluginError(
                f"SHA-256 de manifiesto alterado para {manifest.plugin_id!r}: "
                f"esperado {expected_sha}, obtenido {actual_sha}"
            )

        if (
            expected_data_class is not None
            and expected_data_class not in manifest.allowed_data_classes
        ):
            raise PluginError(
                f"DataClass {expected_data_class.value!r} no permitido por "
                f"plugin {manifest.plugin_id!r}"
            )

        plugin_dir = manifest_path.parent.resolve()
        for rel_asset, expected_asset_sha in manifest.assets_sha256.items():
            asset_path = (plugin_dir / rel_asset).resolve()
            try:
                asset_path.relative_to(plugin_dir)
            except ValueError as exc:
                raise PluginError(
                    f"Escape de ruta en asset de plugin: {rel_asset!r}"
                ) from exc
            if not asset_path.is_file():
                raise PluginError(f"Asset de plugin ausente: {rel_asset!r}")
            actual_asset_sha = sha256_hex(asset_path.read_bytes())
            if actual_asset_sha != expected_asset_sha:
                raise PluginError(
                    f"SHA-256 de asset alterado ({rel_asset}): "
                    f"esperado {expected_asset_sha}, obtenido {actual_asset_sha}"
                )

        tool_specs: dict[tuple[str, str], ToolSpec] = {}
        for decl in manifest.tools:
            phases: frozenset[PhaseName] = frozenset(decl.allowed_phases)
            spec = ToolSpec(
                name=decl.name,
                version=decl.version,
                application_id=manifest.application_id,
                operation=decl.operation,
                resource_class=decl.resource_class,
                idempotent=decl.idempotent,
                allowed_phases=phases,
            )
            tool_specs[(decl.name, decl.version)] = spec

        return LoadedPlugin(
            manifest=manifest,
            manifest_path=manifest_path.resolve(),
            manifest_sha256=actual_sha,
            tool_specs=tool_specs,
        )
