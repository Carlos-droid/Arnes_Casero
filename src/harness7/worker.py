from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
from pathlib import Path
from typing import Any

from harness7.adapters.sqlite import SqliteAdapterError, validate_dml_statement
from harness7.canonical.sqlite_row import (
    RowProjectionSpec,
    read_and_digest_sqlite_projection,
)


def _apply_resource_limits() -> None:
    if sys.platform == "win32":
        return
    import resource

    try:
        resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
        mem_bytes = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    except (ValueError, OSError):
        pass


def _handle_tool(
    phase: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    if tool_name == "file.read":
        target = Path(str(arguments["resolved_target"]))
        content = target.read_text(encoding="utf-8")
        return {"ok": True, "content": content}

    if tool_name == "file.write_atomic":
        if phase != "BUILD":
            return {"ok": False, "error": "WRITE_FORBIDDEN_OUTSIDE_BUILD"}
        target = Path(str(arguments["resolved_target"]))
        content = str(arguments["content"])
        tmp_path = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        with tmp_path.open("wb") as fh:
            fh.write(content.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
        if sys.platform != "win32":
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        return {"ok": True, "written_bytes": len(content.encode("utf-8"))}

    if tool_name == "sqlite.read_projection":
        db_path = Path(str(arguments["resolved_target"]))
        spec = RowProjectionSpec(
            projection_id=str(arguments["projection_id"]),
            table=str(arguments["table"]),
            columns=tuple(str(c) for c in arguments["columns"]),
            primary_key_columns=tuple(str(c) for c in arguments["primary_key_columns"]),
        )
        digest = read_and_digest_sqlite_projection(db_path, spec)
        cols_sql = ", ".join(f'"{c}"' for c in spec.columns)
        uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            rows = [
                list(r) for r in conn.execute(f'SELECT {cols_sql} FROM "{spec.table}"')
            ]
        finally:
            conn.close()
        return {"ok": True, "rows": rows, "state_digest": digest}

    if tool_name == "sqlite.mutate_rows":
        if phase != "BUILD":
            return {"ok": False, "error": "WRITE_FORBIDDEN_OUTSIDE_BUILD"}
        db_path = Path(str(arguments["resolved_target"]))
        spec = RowProjectionSpec(
            projection_id=str(arguments["projection_id"]),
            table=str(arguments["table"]),
            columns=tuple(str(c) for c in arguments["columns"]),
            primary_key_columns=tuple(str(c) for c in arguments["primary_key_columns"]),
        )
        raw_ops = arguments.get("operations", [])
        if not isinstance(raw_ops, list) or not raw_ops:
            return {"ok": False, "error": "EMPTY_SQLITE_OPERATIONS"}
        validated: list[tuple[str, tuple[object, ...]]] = []
        try:
            for item in raw_ops:
                sql_stmt = validate_dml_statement(str(item["sql"]))
                params = tuple(item.get("params", []))
                validated.append((sql_stmt, params))
        except (KeyError, SqliteAdapterError) as exc:
            return {"ok": False, "error": f"INVALID_SQLITE_DML:{exc}"}

        conn = sqlite3.connect(str(db_path), isolation_level=None)
        rows_affected = 0
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for sql_stmt, params in validated:
                    cur = conn.execute(sql_stmt, params)
                    if cur.rowcount > 0:
                        rows_affected += cur.rowcount
                conn.execute("COMMIT")
            except Exception as exc:
                conn.execute("ROLLBACK")
                return {"ok": False, "error": f"SQLITE_TX_ROLLBACK:{exc}"}
        finally:
            conn.close()

        digest = read_and_digest_sqlite_projection(db_path, spec)
        return {
            "ok": True,
            "rows_affected": rows_affected,
            "state_digest": digest,
        }

    if tool_name == "probe.network":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            sock.connect(("1.1.1.1", 80))
            return {"ok": True, "network": "REACHABLE"}
        except OSError as exc:
            return {"ok": False, "error": f"NETWORK_BLOCKED:{exc.errno}"}
        finally:
            sock.close()

    if tool_name == "probe.env":
        return {"ok": True, "env_keys": sorted(os.environ.keys())}

    return {"ok": False, "error": f"UNSUPPORTED_WORKER_TOOL:{tool_name}"}


def main() -> int:
    _apply_resource_limits()
    try:
        raw_in = sys.stdin.buffer.read(1_000_000)
        req = json.loads(raw_in.decode("utf-8"))
        phase = str(req["phase"])
        tool_name = str(req["tool_name"])
        arguments = dict(req.get("arguments", {}))
        result = _handle_tool(phase, tool_name, arguments)
    except Exception as exc:
        result = {"ok": False, "error": f"WORKER_EXCEPTION:{exc}"}

    sys.stdout.write(json.dumps(result, sort_keys=True))
    sys.stdout.flush()
    return 0 if result.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
