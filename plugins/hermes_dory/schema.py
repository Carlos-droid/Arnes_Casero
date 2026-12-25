from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import Field

from harness7.contracts import StrictModel
from harness7.crypto import canonical_json_bytes, sha256_hex

TaskRef = Literal["HERMES-DORY-01", "DORY-PILOT-01"]
ITEM_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"


class HermesDoryInputItem(StrictModel):
    item_id: str = Field(pattern=ITEM_ID_PATTERN)
    source_ref: str = Field(min_length=1, max_length=256)
    value: str = Field(max_length=1024)


class HermesDorySpec(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    task_ref: TaskRef
    items: list[HermesDoryInputItem] = Field(min_length=1, max_length=1000)
    allow_network: bool = False


class PilotRecord(StrictModel):
    item_id: str = Field(pattern=ITEM_ID_PATTERN)
    value_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DoryPilotOutput(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    task_ref: TaskRef
    records: list[PilotRecord] = Field(max_length=1000)
    output_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def compute_records_digest(records: Sequence[PilotRecord]) -> str:
    """Hash SHA-256 canónico independiente del orden de entrada de records."""
    ordered = [r.model_dump() for r in sorted(records, key=lambda r: r.item_id)]
    return sha256_hex(canonical_json_bytes(ordered))


def build_reference_output(
    spec: HermesDorySpec,
    *,
    drop_last: bool = False,
) -> DoryPilotOutput:
    """
    Transformación determinista de referencia:
    value_sha256 = sha256_hex(value.encode('utf-8')).
    drop_last=True omite el último ítem para probar fallo -> reparación.
    """
    selected = spec.items[:-1] if drop_last else spec.items
    records = [
        PilotRecord(
            item_id=item.item_id,
            value_sha256=sha256_hex(item.value.encode("utf-8")),
        )
        for item in selected
    ]
    return DoryPilotOutput(
        task_ref=spec.task_ref,
        records=records,
        output_sha256=compute_records_digest(records),
    )

