from __future__ import annotations

from plugins.animation.live_runner import evaluate_html_samples_an02
from plugins.animation.physics import simulate_bouncing_ball
from plugins.animation.schema import SceneSpec


def test_an02_rejects_unrested_samples_and_accepts_analytical_rest() -> None:
    scene = SceneSpec()

    # Reproduce el modo de fallo de exp04-live: termina con vy negativo sin reposo
    bad_samples = (
        {"t_s": 0.0, "y_m": 2.0, "vy_mps": 0.0, "at_rest": False},
        {"t_s": 6.0, "y_m": 0.0, "vy_mps": -29.27, "at_rest": False},
    )
    bad_res = evaluate_html_samples_an02(
        "<html></html>", scene, runtime_samples=bad_samples
    )
    assert bad_res.verdict.value == "FAIL"
    assert bad_res.ended_at_rest is False

    # Traza analítica exacta (contrato exigido en prompt BUILD y feedback)
    sim = simulate_bouncing_ball(scene)
    good_samples = tuple(
        {
            "t_s": s.t_s,
            "y_m": s.y_m,
            "vy_mps": s.vy_m_s,
            "at_rest": s.at_rest,
        }
        for s in sim.samples
    )
    good_res = evaluate_html_samples_an02(
        "<html></html>", scene, runtime_samples=good_samples
    )
    assert good_res.verdict.value == "PASS"
    assert good_res.ended_at_rest is True

    # Compatibilidad con clave vy_m_s (nombre del dataclass TrajectorySample)
    alt_samples = tuple(
        {
            "t_s": s.t_s,
            "y_m": s.y_m,
            "vy_m_s": s.vy_m_s,
            "at_rest": s.at_rest,
        }
        for s in sim.samples
    )
    alt_res = evaluate_html_samples_an02(
        "<html></html>", scene, runtime_samples=alt_samples
    )
    assert alt_res.verdict.value == "PASS"
    assert alt_res.ended_at_rest is True
