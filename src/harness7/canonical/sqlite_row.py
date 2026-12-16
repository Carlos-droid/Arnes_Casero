from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness7.crypto import sha256_hex

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FORBIDDEN_PROJ_CHARS = ("\x00", "\x1d", "\x1e", "\x1f")


class SqliteCanonicalError(ValueError):
    """Error de validación o canonicalización en sqlite-row/1."""


@dataclass(frozen=True)
class RowProjectionSpec:
    """Especificación de proyección determinista sobre una tabla SQLite."""

    projection_id: str
    table: str
    columns: tuple[str, ...]
    primary_key_columns: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.projection_id or any(
            ch in self.projection_id for ch in _FORBIDDEN_PROJ_CHARS
        ):
            raise SqliteCanonicalError(
                f"projection_id inválido: {self.projection_id!r}"
            )
        if not _IDENTIFIER_RE.match(self.table):
            raise SqliteCanonicalError(f"Nombre de tabla inválido: {self.table!r}")
        if not self.columns:
            raise SqliteCanonicalError("columns no puede estar vacío")
        for col in self.columns:
            if not _IDENTIFIER_RE.match(col):
                raise SqliteCanonicalError(f"Nombre de columna inválido: {col!r}")
        if len(set(self.columns)) != len(self.columns):
            raise SqliteCanonicalError("columns contiene duplicados")
        if not self.primary_key_columns:
            raise SqliteCanonicalError("primary_key_columns no puede estar vacío")
        for pk in self.primary_key_columns:
            if pk not in self.columns:
                raise SqliteCanonicalError(
                    f"Columna PK {pk!r} no está presente en columns"
                )


def _encode_cell(value: object) -> bytes:
    if value is None:
        return b"n"
    if isinstance(value, bool):
        raise SqliteCanonicalError(
            "Los valores booleanos están prohibidos en sqlite-row/1"
        )
    if isinstance(value, int):
        return f"i:{value}".encode()
    if isinstance(value, float):
        raise SqliteCanonicalError(
            "Los valores REAL/float están prohibidos en sqlite-row/1"
        )
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return f"t:{len(raw)}:".encode() + raw
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        return f"b:{raw.hex()}".encode()
    raise SqliteCanonicalError(
        f"Tipo de dato no soportado en sqlite-row/1: {type(value).__name__}"
    )


def _pk_sort_key(value: object) -> tuple[int, int | bytes]:
    if value is None:
        raise SqliteCanonicalError("La clave primaria no puede contener NULL")
    if isinstance(value, bool):
        raise SqliteCanonicalError("La clave primaria no puede ser bool")
    if isinstance(value, int):
        return (0, value)
    if isinstance(value, float):
        raise SqliteCanonicalError("La clave primaria no puede ser float")
    if isinstance(value, str):
        return (1, value.encode("utf-8"))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return (2, bytes(value))
    raise SqliteCanonicalError(
        f"Tipo de PK no soportado en sqlite-row/1: {type(value).__name__}"
    )


def canonicalize_rows(
    spec: RowProjectionSpec,
    rows: Sequence[tuple[object, ...]],
) -> bytes:
    """Serializa una proyección de filas en formato canónico binario sqlite-row/1."""
    header = b"sqlite-row/1\x1d" + spec.projection_id.encode("utf-8") + b"\x1d"
    if not rows:
        return header

    pk_indices = [spec.columns.index(pk) for pk in spec.primary_key_columns]
    keyed_rows: list[tuple[tuple[tuple[int, int | bytes], ...], bytes]] = []
    seen_pks: set[tuple[tuple[int, int | bytes], ...]] = set()

    expected_len = len(spec.columns)
    for row in rows:
        if len(row) != expected_len:
            raise SqliteCanonicalError(
                f"Longitud de fila {len(row)} distinta de {expected_len}"
            )
        pk_tuple = tuple(_pk_sort_key(row[idx]) for idx in pk_indices)
        if pk_tuple in seen_pks:
            raise SqliteCanonicalError("Clave primaria duplicada en proyección")
        seen_pks.add(pk_tuple)

        encoded_cells = b"\x1f".join(_encode_cell(cell) for cell in row)
        keyed_rows.append((pk_tuple, encoded_cells))

    keyed_rows.sort(key=lambda item: item[0])
    body = b"\x1e".join(encoded for _, encoded in keyed_rows)
    return header + body


def sqlite_row_digest(
    spec: RowProjectionSpec,
    rows: Sequence[tuple[object, ...]],
) -> str:
    """Devuelve el SHA-256 hexadecimal de las filas canonicalizadas."""
    return sha256_hex(canonicalize_rows(spec, rows))


def read_and_digest_sqlite_projection(
    db_path: Path,
    spec: RowProjectionSpec,
) -> str:
    """Lee una proyección SQLite en modo solo lectura y calcula su digest."""
    cols_sql = ", ".join(f'"{col}"' for col in spec.columns)
    query = f'SELECT {cols_sql} FROM "{spec.table}"'
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        cur = conn.execute(query)
        raw_rows: list[tuple[Any, ...]] = cur.fetchall()
    except sqlite3.Error as exc:
        raise SqliteCanonicalError(f"Error leyendo proyección SQLite: {exc}") from exc
    finally:
        conn.close()

    normalized_rows = [tuple(row) for row in raw_rows]
    return sqlite_row_digest(spec, normalized_rows)
