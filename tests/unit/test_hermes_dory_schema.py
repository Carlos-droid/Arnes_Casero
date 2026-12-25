from __future__ import annotations

import pytest
from pydantic import ValidationError

from plugins.hermes_dory.schema import (
    HermesDoryInputItem,
    HermesDorySpec,
    build_reference_output,
    compute_records_digest,
)


def _sample_spec() -> HermesDorySpec:
    return HermesDorySpec(
        task_ref="DORY-PILOT-01",
        items=[
            HermesDoryInputItem(item_id="item-1", source_ref="a.txt", value="alpha"),
            HermesDoryInputItem(item_id="item-2", source_ref="b.txt", value="beta"),
            HermesDoryInputItem(item_id="item-3", source_ref="c.txt", value="gamma"),
        ],
    )


def test_schema_valid_and_rejections() -> None:
    spec = _sample_spec()
    assert len(spec.items) == 3

    with pytest.raises(ValidationError):
        HermesDorySpec.model_validate({**spec.model_dump(), "schema_version": "2.0.0"})

    with pytest.raises(ValidationError):
        HermesDorySpec.model_validate({**spec.model_dump(), "extra_field": 1})

    with pytest.raises(ValidationError):
        HermesDoryInputItem(item_id="Bad ID", source_ref="a.txt", value="x")

    with pytest.raises(ValidationError):
        HermesDorySpec(task_ref="DORY-PILOT-01", items=[])


def test_records_digest_order_independent_and_drop_last() -> None:
    spec = _sample_spec()
    out = build_reference_output(spec)
    assert compute_records_digest(out.records) == compute_records_digest(
        list(reversed(out.records))
    )

    partial = build_reference_output(spec, drop_last=True)
    assert len(partial.records) == len(spec.items) - 1

