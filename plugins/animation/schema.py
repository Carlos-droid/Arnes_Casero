from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _ensure_finite(val: float, name: str) -> float:
    if not math.isfinite(val):
        raise ValueError(f"{name} debe ser un número finito")
    return val


class StrictAnimationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GeometrySpec(StrictAnimationModel):
    shape: Literal["sphere", "box", "cylinder"] = "sphere"
    radius_m: float = 0.15

    @field_validator("radius_m")
    @classmethod
    def _val_radius(cls, v: float) -> float:
        _ensure_finite(v, "radius_m")
        if v <= 0.0 or v > 5.0:
            raise ValueError("radius_m debe estar en (0, 5.0]")
        return v


class MaterialSpec(StrictAnimationModel):
    color_hex: str = "#e63946"
    roughness: float = 0.35
    metalness: float = 0.1

    @field_validator("color_hex")
    @classmethod
    def _val_color(cls, v: str) -> str:
        if len(v) != 7 or not v.startswith("#"):
            raise ValueError("color_hex debe tener formato #RRGGBB")
        int(v[1:], 16)
        return v

    @field_validator("roughness", "metalness")
    @classmethod
    def _val_unit_interval(cls, v: float) -> float:
        _ensure_finite(v, "material_param")
        if v < 0.0 or v > 1.0:
            raise ValueError("roughness y metalness deben estar en [0.0, 1.0]")
        return v


class CameraSpec(StrictAnimationModel):
    position_m: tuple[float, float, float] = (0.0, 1.6, 4.5)
    target_m: tuple[float, float, float] = (0.0, 0.8, 0.0)
    fov_deg: float = 45.0

    @field_validator("position_m", "target_m")
    @classmethod
    def _val_vec3(cls, v: tuple[float, float, float]) -> tuple[float, float, float]:
        for comp in v:
            _ensure_finite(comp, "vector_component")
        return v

    @field_validator("fov_deg")
    @classmethod
    def _val_fov(cls, v: float) -> float:
        _ensure_finite(v, "fov_deg")
        if v <= 10.0 or v >= 150.0:
            raise ValueError("fov_deg debe estar en (10, 150)")
        return v


class LightSpec(StrictAnimationModel):
    ambient_intensity: float = 0.6
    directional_intensity: float = 1.2
    directional_position_m: tuple[float, float, float] = (3.0, 6.0, 4.0)

    @field_validator("ambient_intensity", "directional_intensity")
    @classmethod
    def _val_intensity(cls, v: float) -> float:
        _ensure_finite(v, "light_intensity")
        if v < 0.0 or v > 10.0:
            raise ValueError("intensidad de luz fuera de [0, 10]")
        return v

    @field_validator("directional_position_m")
    @classmethod
    def _val_dir_pos(cls, v: tuple[float, float, float]) -> tuple[float, float, float]:
        for comp in v:
            _ensure_finite(comp, "light_position")
        return v


class AnimationBrief(StrictAnimationModel):
    """Brief declarativo en unidades SI (AN-01)."""

    title: str = "Pelota rebotando (SI)"
    height_m: float = 2.0
    restitution: float = 0.65
    gravity: float = 9.81
    duration_s: float = 6.0
    dt_s: float = 1.0 / 120.0
    seed: int = 42

    @field_validator("height_m")
    @classmethod
    def _val_height(cls, v: float) -> float:
        _ensure_finite(v, "height_m")
        if v <= 0.0 or v > 100.0:
            raise ValueError("height_m debe estar en (0, 100.0]")
        return v

    @field_validator("restitution")
    @classmethod
    def _val_restitution(cls, v: float) -> float:
        _ensure_finite(v, "restitution")
        if v < 0.0 or v >= 1.0:
            raise ValueError("restitution debe estar en [0.0, 1.0)")
        return v

    @field_validator("gravity")
    @classmethod
    def _val_gravity(cls, v: float) -> float:
        _ensure_finite(v, "gravity")
        if v <= 0.0 or v > 100.0:
            raise ValueError("gravity debe estar en (0, 100.0]")
        return v

    @field_validator("duration_s")
    @classmethod
    def _val_duration(cls, v: float) -> float:
        _ensure_finite(v, "duration_s")
        if v <= 0.0 or v > 60.0:
            raise ValueError("duration_s debe estar en (0, 60.0]")
        return v

    @field_validator("dt_s")
    @classmethod
    def _val_dt(cls, v: float) -> float:
        _ensure_finite(v, "dt_s")
        if v <= 0.0 or v > 0.05:
            raise ValueError("dt_s debe estar en (0, 0.05]")
        return v


class SceneSpec(StrictAnimationModel):
    """Especificación completa de escena física y visual en SI (AN-01)."""

    schema_version: str = "1.0.0"
    brief: AnimationBrief = Field(default_factory=AnimationBrief)
    geometry: GeometrySpec = Field(default_factory=GeometrySpec)
    material: MaterialSpec = Field(default_factory=MaterialSpec)
    camera: CameraSpec = Field(default_factory=CameraSpec)
    lights: LightSpec = Field(default_factory=LightSpec)
