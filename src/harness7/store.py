from __future__ import annotations

import sqlite3
from pathlib import Path

from harness7.contracts import AttestationStatement


class StoreError(RuntimeError):
    """Error de almacenamiento o lectura de artefactos e índices."""


def connect_sqlite(db_path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Abre una conexión SQLite con row_factory=sqlite3.Row."""
    if read_only:
        if not db_path.exists():
            raise StoreError(f"Base SQLite no existe para lectura: {db_path}")
        uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


class ArtifactStore:
    """Almacén inmutable de artefactos y atestaciones Ed25519."""

    def __init__(self, root_dir: Path, *, read_only: bool = False) -> None:
        self._root = root_dir.resolve()
        self._read_only = read_only
        if not self._read_only:
            self._root.mkdir(parents=True, exist_ok=True)

    def as_read_only(self) -> ArtifactStore:
        """Devuelve una vista de solo lectura del almacén."""
        return ArtifactStore(self._root, read_only=True)

    def _resolve_key(self, store_key: str) -> tuple[Path, Path]:
        if (
            not store_key
            or "\x00" in store_key
            or store_key.startswith(("/", "\\"))
            or ".." in Path(store_key).parts
        ):
            raise StoreError(f"store_key inválido: {store_key!r}")
        base = (self._root / store_key).resolve()
        try:
            base.relative_to(self._root)
        except ValueError as exc:
            raise StoreError(f"Escape de ruta en store_key: {store_key!r}") from exc
        data_path = base.with_name(f"{base.name}.bin")
        att_path = base.with_name(f"{base.name}.att.json")
        return data_path, att_path

    def write_artifact(
        self,
        store_key: str,
        raw_bytes: bytes,
        attestation: AttestationStatement,
    ) -> None:
        """Almacena un artefacto y su atestación firmada."""
        if self._read_only:
            raise StoreError("ArtifactStore está en modo solo lectura")
        data_path, att_path = self._resolve_key(store_key)
        data_path.parent.mkdir(parents=True, exist_ok=True)
        data_path.write_bytes(raw_bytes)
        att_path.write_text(attestation.model_dump_json(), encoding="utf-8")

    def read_artifact(self, store_key: str) -> tuple[bytes, AttestationStatement]:
        """Lee un artefacto y valida el modelo de su atestación."""
        data_path, att_path = self._resolve_key(store_key)
        if not data_path.is_file() or not att_path.is_file():
            raise StoreError(f"Artefacto no encontrado en store: {store_key}")
        raw_bytes = data_path.read_bytes()
        att_text = att_path.read_text(encoding="utf-8")
        att = AttestationStatement.model_validate_json(att_text)
        return raw_bytes, att
