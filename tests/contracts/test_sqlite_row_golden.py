from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from harness7.canonical.sqlite_row import (
    RowProjectionSpec,
    SqliteCanonicalError,
    canonicalize_rows,
    read_and_digest_sqlite_projection,
    sqlite_row_digest,
)


def test_empty_table_canonicalization() -> None:
    spec = RowProjectionSpec(
        projection_id="users.v1",
        table="users",
        columns=("id", "name"),
        primary_key_columns=("id",),
    )
    payload = canonicalize_rows(spec, [])
    assert payload == b"sqlite-row/1\x1dusers.v1\x1d"
    assert len(sqlite_row_digest(spec, [])) == 64


def test_integers_zero_and_negative() -> None:
    spec = RowProjectionSpec(
        projection_id="nums.v1",
        table="nums",
        columns=("k", "v"),
        primary_key_columns=("k",),
    )
    payload = canonicalize_rows(spec, [(0, 0), (-42, 7)])
    assert payload == b"sqlite-row/1\x1dnums.v1\x1di:-42\x1fi:7\x1ei:0\x1fi:0"


def test_null_multibyte_text_and_blob() -> None:
    spec = RowProjectionSpec(
        projection_id="mixed.v1",
        table="mixed",
        columns=("id", "note", "raw"),
        primary_key_columns=("id",),
    )
    payload = canonicalize_rows(
        spec,
        [(1, "áéíóú 🚀", b"\x00\xab\xff"), (2, None, b"")],
    )
    # "áéíóú 🚀" = 10 + 1 + 4 = 15 bytes UTF-8
    assert b"t:15:\xc3\xa1\xc3\xa9\xc3\xad\xc3\xb3\xc3\xba \xf0\x9f\x9a\x80" in payload
    assert b"b:00abff" in payload
    assert b"\x1ei:2\x1fn\x1fb:" in payload


def test_binary_order_overrides_sqlite_nocase(tmp_path: Path) -> None:
    db_path = tmp_path / "nocase.db"
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("CREATE TABLE items (code TEXT COLLATE NOCASE, val INTEGER)")
            conn.execute("INSERT INTO items VALUES ('b', 1), ('A', 2), ('a', 3)")
    finally:
        conn.close()

    spec = RowProjectionSpec(
        projection_id="items.nocase.v1",
        table="items",
        columns=("code", "val"),
        primary_key_columns=("code",),
    )
    digest_from_db = read_and_digest_sqlite_projection(db_path, spec)
    # En orden binario ASCII: 'A' (0x41) < 'a' (0x61) < 'b' (0x62)
    expected_digest = sqlite_row_digest(spec, [("A", 2), ("a", 3), ("b", 1)])
    assert digest_from_db == expected_digest


def test_composite_primary_key_and_delimiter_injection() -> None:
    spec = RowProjectionSpec(
        projection_id="comp.v1",
        table="comp",
        columns=("p1", "p2", "data"),
        primary_key_columns=("p1", "p2"),
    )
    # Cadena que contiene delimitadores 0x1D, 0x1E y 0x1F literales
    tricky = "a\x1fb\x1ec\x1dd"
    d1 = sqlite_row_digest(spec, [(1, 2, tricky), (1, 1, "ok")])
    d2 = sqlite_row_digest(spec, [(1, 1, "ok"), (1, 2, tricky)])
    assert d1 == d2


@pytest.mark.parametrize(
    "bad_rows",
    [
        [(1, 3.14)],  # REAL prohibido
        [(1, True)],  # bool prohibido
        [(1, "x"), (1, "y")],  # PK duplicada
        [(None, "x")],  # PK NULL
        [(1,)],  # longitud de fila incorrecta
    ],
)
def test_rejects_invalid_types_and_pks(bad_rows: list[tuple[object, ...]]) -> None:
    spec = RowProjectionSpec(
        projection_id="strict.v1",
        table="strict",
        columns=("id", "val"),
        primary_key_columns=("id",),
    )
    with pytest.raises(SqliteCanonicalError):
        canonicalize_rows(spec, bad_rows)


def test_rejects_invalid_projection_id() -> None:
    with pytest.raises(SqliteCanonicalError):
        RowProjectionSpec(
            projection_id="bad\x1did",
            table="t",
            columns=("id",),
            primary_key_columns=("id",),
        )
