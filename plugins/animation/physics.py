from __future__ import annotations

import math
from dataclasses import dataclass

from harness7.contracts import CriterionVerdict
from plugins.animation.schema import SceneSpec


@dataclass(frozen=True)
class TrajectorySample:
    t_s: float
    y_m: float
    vy_m_s: float
    at_rest: bool


@dataclass(frozen=True)
class PhysicsSimulationResult:
    samples: tuple[TrajectorySample, ...]
    impact_times_s: tuple[float, ...]
    peak_heights_m: tuple[float, ...]
    min_y_m: float
    ended_at_rest: bool


@dataclass(frozen=True)
class PhysicsOracleResult:
    verdict: CriterionVerdict
    reason: str
    max_energy_ratio_error: float
    impact_count: int
    ended_at_rest: bool


def simulate_bouncing_ball(
    scene: SceneSpec,
    *,
    rest_velocity_eps: float = 0.05,
) -> PhysicsSimulationResult:
    """
    Simulador físico determinista en unidades SI de caída libre y rebote elástico.
    Usa integración analítica exacta por subpaso de impacto para garantizar:
    - No penetración del suelo: y(t) >= 0 en todo instante.
    - Disipación exacta de energía: h_{k+1} = e^2 * h_k.
    - Parada determinista cuando la velocidad de rebote cae bajo rest_velocity_eps.
    """
    brief = scene.brief
    y = brief.height_m
    vy = 0.0
    g = brief.gravity
    e = brief.restitution
    dt = brief.dt_s
    steps = max(1, int(round(brief.duration_s / dt)))

    samples: list[TrajectorySample] = [
        TrajectorySample(t_s=0.0, y_m=y, vy_m_s=vy, at_rest=False)
    ]
    impacts: list[float] = []
    peaks: list[float] = [y]
    at_rest = False
    min_y = y

    for step in range(1, steps + 1):
        t_cur = step * dt
        if at_rest:
            samples.append(
                TrajectorySample(t_s=t_cur, y_m=0.0, vy_m_s=0.0, at_rest=True)
            )
            continue

        remaining = dt
        while remaining > 1e-12 and not at_rest:
            # y(s) = y + vy*s - 0.5*g*s^2
            y_next = y + vy * remaining - 0.5 * g * remaining * remaining
            vy_next = vy - g * remaining

            if y_next < 0.0:
                # Tiempo exacto al impacto: 0.5*g*s^2 - vy*s - y = 0
                disc = max(0.0, vy * vy + 2.0 * g * y)
                t_hit = (vy + math.sqrt(disc)) / g
                t_hit = max(0.0, min(remaining, t_hit))
                v_impact = vy - g * t_hit
                v_rebound = -e * v_impact
                impacts.append((t_cur - remaining) + t_hit)

                if v_rebound < rest_velocity_eps:
                    y = 0.0
                    vy = 0.0
                    at_rest = True
                    remaining = 0.0
                else:
                    y = 0.0
                    vy = v_rebound
                    peaks.append((v_rebound * v_rebound) / (2.0 * g))
                    remaining -= t_hit
            else:
                y = y_next
                vy = vy_next
                remaining = 0.0

        min_y = min(min_y, y)
        samples.append(
            TrajectorySample(
                t_s=round(t_cur, 6),
                y_m=round(max(0.0, y), 6),
                vy_m_s=round(vy, 6),
                at_rest=at_rest,
            )
        )

    return PhysicsSimulationResult(
        samples=tuple(samples),
        impact_times_s=tuple(impacts),
        peak_heights_m=tuple(peaks),
        min_y_m=min_y,
        ended_at_rest=at_rest,
    )


def evaluate_an02(
    scene: SceneSpec,
    sim: PhysicsSimulationResult,
    *,
    rel_tol: float = 0.02,
) -> PhysicsOracleResult:
    """
    Oráculo físico determinista AN-02:
    1. No penetración del suelo: min_y_m >= 0.
    2. Disipación de energía en rebotes: h_{k+1} ~= e^2 * h_k dentro de rel_tol.
    3. Parada final acreditada (ended_at_rest == True) cuando duration_s es suficiente.
    """
    if not sim.samples:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason="Simulación sin muestras",
            max_energy_ratio_error=1.0,
            impact_count=0,
            ended_at_rest=False,
        )

    if sim.min_y_m < -1e-9:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.FAIL,
            reason=f"Penetración de suelo detectada: min_y_m={sim.min_y_m}",
            max_energy_ratio_error=1.0,
            impact_count=len(sim.impact_times_s),
            ended_at_rest=sim.ended_at_rest,
        )

    e2 = scene.brief.restitution * scene.brief.restitution
    max_err = 0.0
    if len(sim.peak_heights_m) >= 2:
        for k in range(len(sim.peak_heights_m) - 1):
            h_k = sim.peak_heights_m[k]
            h_next = sim.peak_heights_m[k + 1]
            if h_k <= 1e-6:
                continue
            expected_next = e2 * h_k
            rel_err = abs(h_next - expected_next) / max(expected_next, 1e-6)
            max_err = max(max_err, rel_err)
            if rel_err > rel_tol:
                return PhysicsOracleResult(
                    verdict=CriterionVerdict.FAIL,
                    reason=(
                        f"Violación de disipación de energía en rebote {k + 1}: "
                        f"h_next={h_next:.4f} vs esperado {expected_next:.4f}"
                    ),
                    max_energy_ratio_error=max_err,
                    impact_count=len(sim.impact_times_s),
                    ended_at_rest=sim.ended_at_rest,
                )

    if not sim.ended_at_rest:
        return PhysicsOracleResult(
            verdict=CriterionVerdict.FAIL,
            reason="La pelota no alcanzó el estado de reposo dentro de duration_s",
            max_energy_ratio_error=max_err,
            impact_count=len(sim.impact_times_s),
            ended_at_rest=False,
        )

    return PhysicsOracleResult(
        verdict=CriterionVerdict.PASS,
        reason=(
            f"Física AN-02 acreditada: {len(sim.impact_times_s)} impactos, "
            f"error máximo energía={max_err:.6f}, reposo alcanzado"
        ),
        max_energy_ratio_error=max_err,
        impact_count=len(sim.impact_times_s),
        ended_at_rest=True,
    )
