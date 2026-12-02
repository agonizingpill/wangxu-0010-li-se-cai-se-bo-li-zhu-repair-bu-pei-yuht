import pytest

from core.errors import DomainError
from domain.demo_coupons import coupons
from domain.estimator import holdout_residuals
from domain.supplements import rank_uncalibrated


def sample_rows():
    rows = []
    for body in coupons():
        rows.append({
            "code": body.code, "panel": body.panel,
            **{f"dry_{key}": value for key, value in zip("rgb", body.dry_rgb)},
            **{f"set_{key}": value for key, value in zip("rgb", body.cured_rgb)},
            "reflection_pct": body.reflection_pct,
        })
    return rows


def bead(code, dry, reflection=32.0):
    return {"code": code, "dry_r": dry[0], "dry_g": dry[1], "dry_b": dry[2], "reflection_pct": reflection}


def test_holdout_residuals_cover_every_training_observation():
    rows = sample_rows()
    selected, residuals = holdout_residuals(rows)
    assert len(selected) == len(residuals) == 80
    assert all(value > 0 for value in residuals)
    assert {row["panel"] for row in selected} == {f"MOCK-{number}" for number in range(1, 6)}


def test_ranking_orders_by_estimated_miss_from_similar_dry_coupons():
    rows = sample_rows()
    off_palette = bead("BEAD-OFF", (20, 20, 210), 12.0)
    on_palette = bead("BEAD-NEAR", (43, 132, 145), 32.0)
    ranking = rank_uncalibrated(rows, [on_palette, off_palette], set())
    assert [row["bead_code"] for row in ranking] == ["BEAD-OFF", "BEAD-NEAR"]
    assert ranking[0]["estimated_color_error_d76"] > ranking[1]["estimated_color_error_d76"]


def test_ranking_skips_beads_that_already_have_a_supplemental_reading():
    rows = sample_rows()
    beads = [bead(f"BEAD-{index}", (40 + index * 8, 128, 142)) for index in range(6)]
    ranking = rank_uncalibrated(rows, beads, {f"BEAD-{index}" for index in (0, 2)})
    assert {row["bead_code"] for row in ranking} == {"BEAD-1", "BEAD-3", "BEAD-4", "BEAD-5"}


def test_ranking_needs_a_real_training_set():
    with pytest.raises(DomainError):
        rank_uncalibrated(sample_rows()[:10], [bead("BEAD-X", (40, 128, 142))], set())
