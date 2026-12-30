import numpy as np

from src.evaluation.synthetic_validation import (
    cross_shore_offsets,
    evaluate_shoreline_prediction,
    make_cloud_masks,
    make_synthetic_scene,
    run_dem_sensitivity_analysis,
    run_sensitivity_analysis,
)


def test_cross_shore_metrics_recover_known_parallel_offset():
    x = np.linspace(0.0, 100.0, 101)
    truth = np.column_stack([x, np.full_like(x, 50.0)])
    prediction = np.column_stack([x, np.full_like(x, 52.0)])

    offsets = cross_shore_offsets(prediction, truth, pixel_size_m=10.0, spacing_px=10.0)
    metrics = evaluate_shoreline_prediction(prediction, truth, pixel_size_m=10.0, spacing_px=10.0)

    assert offsets.size > 0
    assert np.isclose(metrics["Bias_m"], 20.0, atol=1e-5)
    assert np.isclose(metrics["MAE_m"], 20.0, atol=1e-5)
    assert np.isclose(metrics["RMSE_m"], 20.0, atol=1e-5)
    assert metrics["P95_m"] == metrics["MAE_m"]


def test_cloud_mask_families_are_reproducible_and_intersect_truth():
    scene = make_synthetic_scene(height=100, width=220, seed=11)
    first = make_cloud_masks(scene.target["water_score"].shape, scene.truth_shoreline, repeats=2, seed=7)
    second = make_cloud_masks(scene.target["water_score"].shape, scene.truth_shoreline, repeats=2, seed=7)

    assert {item["mask_type"] for item in first} == {"block", "coastal_band", "scattered"}
    assert all(item["shoreline_intersects"] for item in first)
    assert all(np.array_equal(left["mask"], right["mask"]) for left, right in zip(first, second))


def test_sensitivity_matches_delta_z_over_slope():
    rows = run_sensitivity_analysis(slopes_percent=(1.0, 2.0), deltas_m=(0.2,), pixel_size_m=10.0)
    by_slope = {row["terrain_slope_percent"]: row for row in rows}

    assert np.isclose(by_slope[1.0]["observed_abs_shift_m"], 20.0, atol=1e-3)
    assert np.isclose(by_slope[2.0]["observed_abs_shift_m"], 10.0, atol=1e-3)
    assert max(row["absolute_shift_error_m"] for row in rows) < 1e-3


def test_dem_sensitivity_is_explicitly_synthetic():
    rows = run_dem_sensitivity_analysis(slopes_percent=(1.0,), deltas_m=(0.4,), pixel_size_m=10.0)

    assert len(rows) == 1
    assert rows[0]["dem_source"] == "synthetic_GLO30_like_perturbation"
    assert rows[0]["status"].startswith("SYNTHETIC_DEM_PROPAGATION")
    assert rows[0]["dem_induced_shift_error_m"] >= 0.0
