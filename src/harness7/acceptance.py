from __future__ import annotations

import json
from pathlib import Path

from harness7.contracts import (
    LifecycleStatus,
    RunContext,
    RunLifecycle,
    VersionSet,
)
from harness7.crypto import utc_now_z
from harness7.store import connect_sqlite

ACCEPTANCE_DDL = """
CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id TEXT PRIMARY KEY,
    versions_json TEXT NOT NULL,
    required_profiles_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    context_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PLANNED', 'RUNNING', 'SEALED', 'ABORTED')),
    candidate_seq INTEGER NOT NULL DEFAULT 0,
    verify_returns INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""


class AcceptanceError(ValueError):
    """Error de ciclo de vida o registro de campañas y ejecuciones."""


class AcceptanceService:
    """Registro autoritativo en SQLite de campañas, RunContext y ciclo de vida."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                conn.executescript(ACCEPTANCE_DDL)
        finally:
            conn.close()

    def register_campaign(
        self,
        campaign_id: str,
        versions: VersionSet,
        required_profiles: list[str],
    ) -> None:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                existing = conn.execute(
                    "SELECT campaign_id FROM campaigns WHERE campaign_id = ?",
                    (campaign_id,),
                ).fetchone()
                if existing is not None:
                    raise AcceptanceError(f"Campaña ya registrada: {campaign_id}")
                conn.execute(
                    """
                    INSERT INTO campaigns (
                        campaign_id, versions_json, required_profiles_json, created_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        campaign_id,
                        versions.model_dump_json(),
                        json.dumps(required_profiles),
                        now_z,
                    ),
                )
        finally:
            conn.close()

    def plan_run(self, context: RunContext) -> RunLifecycle:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                camp = conn.execute(
                    "SELECT versions_json FROM campaigns WHERE campaign_id = ?",
                    (context.campaign_id,),
                ).fetchone()
                if camp is None:
                    raise AcceptanceError(
                        f"Campaña no registrada: {context.campaign_id}"
                    )
                camp_versions = VersionSet.model_validate_json(
                    str(camp["versions_json"])
                )
                if camp_versions != context.versions:
                    raise AcceptanceError(
                        "VersionSet del RunContext no coincide con la campaña"
                    )
                existing_run = conn.execute(
                    "SELECT run_id FROM runs WHERE run_id = ?",
                    (context.run_id,),
                ).fetchone()
                if existing_run is not None:
                    raise AcceptanceError(f"run_id ya registrado: {context.run_id}")
                conn.execute(
                    """
                    INSERT INTO runs (
                        run_id, campaign_id, context_json, status,
                        candidate_seq, verify_returns, updated_at
                    ) VALUES (?, ?, ?, 'PLANNED', 0, 0, ?)
                    """,
                    (
                        context.run_id,
                        context.campaign_id,
                        context.model_dump_json(),
                        now_z,
                    ),
                )
        finally:
            conn.close()
        return RunLifecycle(
            run_id=context.run_id,
            status=LifecycleStatus.PLANNED,
            candidate_seq=0,
            verify_returns=0,
            updated_at=now_z,
        )

    def start(self, run_id: str) -> RunLifecycle:
        return self._transition(
            run_id=run_id,
            allowed_from={LifecycleStatus.PLANNED},
            new_status=LifecycleStatus.RUNNING,
        )

    def seal(self, run_id: str) -> RunLifecycle:
        return self._transition(
            run_id=run_id,
            allowed_from={LifecycleStatus.RUNNING},
            new_status=LifecycleStatus.SEALED,
        )

    def abort(self, run_id: str) -> RunLifecycle:
        return self._transition(
            run_id=run_id,
            allowed_from={
                LifecycleStatus.PLANNED,
                LifecycleStatus.RUNNING,
                LifecycleStatus.SEALED,
            },
            new_status=LifecycleStatus.ABORTED,
        )

    def next_candidate_seq(self, run_id: str) -> int:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    "SELECT status, candidate_seq FROM runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise AcceptanceError(f"run_id no encontrado: {run_id}")
                status = LifecycleStatus(str(row["status"]))
                if status != LifecycleStatus.RUNNING:
                    raise AcceptanceError(
                        "No se puede incrementar candidate_seq en estado "
                        f"{status.value}"
                    )
                new_seq = int(row["candidate_seq"]) + 1
                conn.execute(
                    "UPDATE runs SET candidate_seq = ?, updated_at = ? "
                    "WHERE run_id = ?",
                    (new_seq, now_z, run_id),
                )
                return new_seq
        finally:
            conn.close()

    def record_verify_return(self, run_id: str) -> RunLifecycle:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    "SELECT status, candidate_seq, verify_returns "
                    "FROM runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise AcceptanceError(f"run_id no encontrado: {run_id}")
                new_returns = int(row["verify_returns"]) + 1
                conn.execute(
                    "UPDATE runs SET verify_returns = ?, updated_at = ? "
                    "WHERE run_id = ?",
                    (new_returns, now_z, run_id),
                )
                return RunLifecycle(
                    run_id=run_id,
                    status=LifecycleStatus(str(row["status"])),
                    candidate_seq=int(row["candidate_seq"]),
                    verify_returns=new_returns,
                    updated_at=now_z,
                )
        finally:
            conn.close()

    def get_run_state(self, run_id: str) -> tuple[RunContext, RunLifecycle]:
        conn = connect_sqlite(self._db_path, read_only=True)
        try:
            row = conn.execute(
                """
                SELECT run_id, context_json, status, candidate_seq,
                       verify_returns, updated_at
                FROM runs
                WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            raise AcceptanceError(f"run_id no encontrado: {run_id}")

        context = RunContext.model_validate_json(str(row["context_json"]))
        lifecycle = RunLifecycle(
            run_id=str(row["run_id"]),
            status=LifecycleStatus(str(row["status"])),
            candidate_seq=int(row["candidate_seq"]),
            verify_returns=int(row["verify_returns"]),
            updated_at=str(row["updated_at"]),
        )
        return context, lifecycle

    def _transition(
        self,
        *,
        run_id: str,
        allowed_from: set[LifecycleStatus],
        new_status: LifecycleStatus,
    ) -> RunLifecycle:
        now_z = utc_now_z()
        conn = connect_sqlite(self._db_path, read_only=False)
        try:
            with conn:
                row = conn.execute(
                    "SELECT status, candidate_seq, verify_returns "
                    "FROM runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if row is None:
                    raise AcceptanceError(f"run_id no encontrado: {run_id}")
                current = LifecycleStatus(str(row["status"]))
                if current not in allowed_from:
                    raise AcceptanceError(
                        f"Transición inválida {current.value} -> {new_status.value}"
                    )
                conn.execute(
                    "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ?",
                    (new_status.value, now_z, run_id),
                )
                return RunLifecycle(
                    run_id=run_id,
                    status=new_status,
                    candidate_seq=int(row["candidate_seq"]),
                    verify_returns=int(row["verify_returns"]),
                    updated_at=now_z,
                )
        finally:
            conn.close()
