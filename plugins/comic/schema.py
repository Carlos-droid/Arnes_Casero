from __future__ import annotations

from typing import Literal

from pydantic import Field

from harness7.contracts import StrictModel

GridLayout = Literal["2+2+2", "2+1+2", "1+2+2"]


class ComicSceneState(StrictModel):
    """Contrato inmutable de continuidad por página/escena (CM-01)."""

    page_num: int = Field(ge=1)
    scene_id: str = Field(min_length=1)
    grid: GridLayout = "2+2+2"
    text_free: bool = True
    expected_px_width: int = Field(default=2079, ge=100)
    expected_px_height: int = Field(default=3142, ge=100)
    palette_hex: tuple[str, ...] = ("#F8F0E3", "#E8A135", "#4A6A87", "#101010")
    spatial_anchors: dict[str, str] = Field(default_factory=dict)
    prop_cardinalities: dict[str, int] = Field(default_factory=dict)
    outfit_locks: dict[str, str] = Field(default_factory=dict)
