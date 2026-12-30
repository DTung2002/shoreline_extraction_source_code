import json

import numpy as np
from rasterio.enums import Resampling
from shapely.geometry import MultiLineString, Polygon

import src.pipeline.run_water_detection as run_water_detection
from src.io.stac_search import get_band_asset_urls
from src.pipeline.demo_outputs import save_rgb_png, write_phase_dashboard
from src.analysis.visualize import _format_overview_panel_title
from src.evaluation.geometry_metrics import hausdorff_distance
from src.evaluation.multi_baseline import (
    build_multi_baseline_results,
    compute_multi_baseline_agreement,
)
from src.evaluation.transect_metrics import create_perpendicular_transects
from src.features.indices import compute_awei_sh, compute_ndwi
from src.model.water_score import (
    compute_awei_water_score,
    compute_slope_logit_penalty,
)
from src.pipeline.run_water_detection import select_recommended_shoreline
from src.preprocessing.masking import build_clear_mask, build_scl_clear_mask
from src.postprocess.tidal_datum_correction import (
    apply_tidal_datum_correction,
    apply_tidal_level_normalization,
)
from src.postprocess.smooth import densify_line, refine_shorelines
from src.shoreline.levelset import extract_shoreline
from src.water_detection.orchestrator import (
    _accept_candidate_by_reference_shape,
    _apply_clear_observation_anchor_to_result,
    _apply_final_temporal_gap_bridge,
    _apply_land_boundary_guard,
    _apply_temporal_reference_guide,
    _bridge_shorelines_with_guide,
    _build_temporal_water_score_candidate,
    _extend_shoreline_endpoints_to_image_boundary,
    _preserve_observed_clear_shorelines,
    _regularize_cloud_backfilled_shorelines,
    _regularize_cloud_near_closed_loops,
    _regularize_cloud_reference_detours,
    _regularize_high_elevation_temporal_shoreline,
    run_method_suite,
    save_method_artifacts,
)
from src.water_detection.scene_loader import _load_remote_scl_clear_mask
from src.water_detection.workflows import (
    _build_land_support_mask,
    _filter_cloud_edge_noise,
    run_awei_water_detection,
)


def test_compute_ndwi_masked():
    green = np.array([[1.0, 2.0], [3.0, 4.0]], dtype=float)
    nir = np.array([[1.0, 1.0], [4.0, 4.0]], dtype=float)
    mask = np.array([[True, False], [True, False]])

    ndwi = compute_ndwi(green, nir, mask=mask)
    assert np.all(ndwi[~mask] == -1.0)
    assert ndwi[0, 0] > ndwi[1, 0]


def test_compute_ndwi_uint16_does_not_overflow():
    green = np.array([[1200, 1400]], dtype=np.uint16)
    nir = np.array([[3600, 1000]], dtype=np.uint16)

    ndwi = compute_ndwi(green, nir)

    assert np.all(np.isfinite(ndwi))
    assert np.isclose(ndwi[0, 0], -0.5)
    assert np.isclose(ndwi[0, 1], (1400.0 - 1000.0) / (1400.0 + 1000.0))


def test_compute_awei_sh_uses_swir2_and_is_scale_invariant():
    reflectance = [0.10, 0.20, 0.05, 0.03, 0.02]
    expected = 0.10 + 2.5 * 0.20 - 1.5 * (0.05 + 0.03) - 0.25 * 0.02

    score_reflectance = compute_awei_sh(*reflectance)
    score_dn = compute_awei_sh(*[value * 10000.0 for value in reflectance])

    assert np.isclose(score_reflectance, expected)
    assert np.isclose(score_dn, expected)


def test_awei_water_score_has_zero_threshold_at_half():
    awei = np.array([[-0.1, 0.0, 0.1]], dtype=np.float32)
    score = compute_awei_water_score(awei, threshold=0.0, scale=12.0)

    assert score[0, 0] < 0.5
    assert np.isclose(score[0, 1], 0.5)
    assert score[0, 2] > 0.5


def test_awei_land_support_blocks_negative_index_inland_patch():
    water_score = np.ones((80, 120), dtype=np.float32)
    awei = np.ones_like(water_score, dtype=np.float32)
    awei[25:55, 75:105] = -0.2

    land_support = _build_land_support_mask(
        {
            "water_score": water_score,
            "awei_observed": awei,
            "clear_mask": np.ones_like(water_score, dtype=bool),
            "nodata_mask": np.zeros_like(water_score, dtype=bool),
        },
        water_score,
        threshold=0.5,
    )

    assert land_support[40, 90]
    assert not land_support[10, 10]


def test_land_boundary_guard_snaps_inland_vertices_to_supported_boundary():
    result = {
        "method": "awei",
        "shorelines": [
            np.array([[5.0, 20.0], [6.0, 20.0], [7.0, 20.0]], dtype=np.float32)
        ],
        "postprocess": {},
    }
    land_mask = np.ones((60, 60), dtype=bool)
    land_mask[30:, :] = False

    guarded = _apply_land_boundary_guard(
        result,
        {"land_mask": land_mask},
    )

    assert guarded["postprocess"]["land_boundary_guard"]["applied"]
    assert guarded["postprocess"]["land_boundary_guard"]["snapped_vertices"] == 3
    assert np.allclose(guarded["shorelines"][0][:, 1], 30.0)


def test_extract_shoreline_drops_isolated_water():
    water_score_map = np.zeros((20, 20), dtype=float)
    water_score_map[1:8, 1:8] = 1.0
    water_score_map[12:18, 12:18] = 1.0

    contours = extract_shoreline(
        water_score_map,
        level=0.5,
        min_area=1,
        max_segments=10,
        min_length=1,
        closing_size=1,
    )
    assert len(contours) == 0


def test_extract_shoreline_border_ocean_detected():
    water_score_map = np.zeros((80, 80), dtype=float)
    water_score_map[40:, :] = 1.0
    land_mask = np.zeros((80, 80), dtype=bool)
    land_mask[:40, :] = True

    contours = extract_shoreline(
        water_score_map,
        land_mask=land_mask,
        level=0.5,
        min_area=1,
        min_length=1,
        closing_size=1,
        prune_sigma=0,
    )

    assert len(contours) >= 1


def test_extract_shoreline_never_returns_points_inside_exclusion_mask():
    water_score_map = np.zeros((120, 180), dtype=float)
    water_score_map[60:, :] = 1.0
    land_mask = np.zeros_like(water_score_map, dtype=bool)
    land_mask[:60, :] = True
    exclusion_mask = np.zeros_like(water_score_map, dtype=bool)
    exclusion_mask[55:66, 80:100] = True

    contours = extract_shoreline(
        water_score_map,
        land_mask=land_mask,
        level=0.5,
        min_area=1,
        min_length=1,
        closing_size=1,
        prune_sigma=0,
        exclusion_mask=exclusion_mask,
        exclusion_buffer_px=0,
    )

    assert contours
    for segment in contours:
        cols = np.clip(np.rint(segment[:, 0]).astype(int), 0, exclusion_mask.shape[1] - 1)
        rows = np.clip(np.rint(segment[:, 1]).astype(int), 0, exclusion_mask.shape[0] - 1)
        assert not exclusion_mask[rows, cols].any()


def test_extract_shoreline_drops_interior_ocean_contours_without_land_support():
    water_score_map = np.ones((30, 30), dtype=float)
    water_score_map[:, :10] = 0.0
    water_score_map[10:20, 18:26] = 0.0
    land_mask = np.zeros((30, 30), dtype=bool)
    land_mask[:, :10] = True

    contours = extract_shoreline(
        water_score_map,
        land_mask=land_mask,
        level=0.5,
        min_area=1,
        min_length=1,
        closing_size=1,
    )

    assert len(contours) == 1


def test_densify_line_accepts_multiline_input():
    line = MultiLineString(
        [
            [(0, 0), (1, 0)],
            [(0, 0), (3, 0)],
        ]
    )

    dense = densify_line(line, factor=3)

    assert dense is not None
    assert dense.length > 0


def test_geometry_metrics_accept_polygon_ground_truth():
    pred = MultiLineString([[(0, 0), (1, 0)]])
    target = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])

    distance = hausdorff_distance(pred, target)

    assert distance >= 0


def test_clear_mask_keeps_bright_sand_and_urban_surfaces_clear():
    b02 = np.full((1, 9), 0.08, dtype=np.float32)
    b03 = np.full((1, 9), 0.08, dtype=np.float32)
    b04 = np.full((1, 9), 0.08, dtype=np.float32)
    nir = np.full((1, 9), 0.10, dtype=np.float32)
    swir = np.full((1, 9), 0.08, dtype=np.float32)
    b02[0, 0], b03[0, 0], b04[0, 0], nir[0, 0], swir[0, 0] = 0.36, 0.35, 0.34, 0.42, 0.30
    b02[0, 8], b03[0, 8], b04[0, 8], nir[0, 8], swir[0, 8] = 0.30, 0.35, 0.40, 0.34, 0.52

    clear = build_clear_mask(b02, b03, b04, nir, swir)

    assert not clear[0, 0]
    assert clear[0, 8]


def test_build_scl_clear_mask_preserves_existing_blocked_classes():
    scl = np.array(
        [
            [0, 1, 2, 3],
            [4, 5, 6, 7],
            [8, 9, 10, 11],
        ],
        dtype=np.float32,
    )

    clear = build_scl_clear_mask(scl)

    expected = np.array(
        [
            [False, False, True, False],
            [True, True, True, True],
            [False, False, False, False],
        ],
        dtype=bool,
    )
    assert np.array_equal(clear, expected)


def test_remote_scl_clear_mask_uses_nearest_resampling(monkeypatch):
    captured = {}

    def fake_read_band_remote(asset_urls, band, target_profile=None, resampling=None):
        captured["asset_urls"] = asset_urls
        captured["band"] = band
        captured["target_profile"] = target_profile
        captured["resampling"] = resampling
        return np.array([[4, 8], [6, 10]], dtype=np.float32), {}

    monkeypatch.setattr(
        "src.water_detection.scene_loader.read_band_remote",
        fake_read_band_remote,
    )
    profile = {"height": 2, "width": 2}

    clear = _load_remote_scl_clear_mask({"SCL": "scl.tif"}, profile)

    assert captured["band"] == "SCL"
    assert captured["target_profile"] is profile
    assert captured["resampling"] == Resampling.nearest
    assert np.array_equal(clear, np.array([[True, False], [True, False]], dtype=bool))


def test_water_score_workflow_returns_metadata():
    water_score = np.zeros((600, 600), dtype=np.float32)
    water_score[300:, :] = 1.0
    land_mask = np.zeros((600, 600), dtype=bool)
    land_mask[:300, :] = True

    result = run_awei_water_detection(
        {
            "water_score": water_score,
            "land_mask": land_mask,
        },
        upsample=1,
    )

    assert result["method"] == "awei"
    assert result["display_range"] == (0.0, 1.0)
    assert len(result["shorelines"]) >= 1


def test_water_score_workflow_does_not_draw_shoreline_inside_cloud_mask():
    height, width = 800, 1400
    clear_mask = np.ones((height, width), dtype=bool)
    clear_mask[392:408, 680:720] = False
    nodata_mask = np.zeros((height, width), dtype=bool)
    land_mask = np.zeros((height, width), dtype=bool)
    land_mask[:400, :] = True

    water_score = np.zeros((height, width), dtype=np.float32)
    water_score[400:, :] = 1.0
    scene_inputs = {
        "water_score": water_score,
        "water_score_observed": water_score,
        "clear_mask": clear_mask,
        "nodata_mask": nodata_mask,
        "land_mask": land_mask,
    }

    result = run_awei_water_detection(scene_inputs, upsample=1)
    assert result["shorelines"]
    assert result["postprocess"]["cloud_exclusion"]["applied"]
    for segment in result["shorelines"]:
        cols = np.clip(np.rint(segment[:, 0]).astype(int), 0, width - 1)
        rows = np.clip(np.rint(segment[:, 1]).astype(int), 0, height - 1)
        assert clear_mask[rows, cols].all()


def test_build_multi_baseline_results_produces_independent_baselines():
    height, width = 160, 220
    b03 = np.zeros((height, width), dtype=np.float32)
    nir = np.zeros((height, width), dtype=np.float32)
    swir = np.zeros((height, width), dtype=np.float32)

    b03[:80, :] = 0.08
    nir[:80, :] = 0.02
    swir[:80, :] = 0.01
    b03[80:, :] = 0.05
    nir[80:, :] = 0.20
    swir[80:, :] = 0.22

    clear_mask = np.ones((height, width), dtype=bool)
    nodata_mask = np.zeros((height, width), dtype=bool)
    land_mask = np.zeros((height, width), dtype=bool)
    land_mask[80:, :] = True
    water_score = np.where(np.arange(height)[:, None] < 80, 1.0, 0.0).astype(np.float32)

    scene_inputs = {
        "b03": b03,
        "nir": nir,
        "swir": swir,
        "ndwi": compute_ndwi(b03, nir, mask=clear_mask),
        "mndwi": (b03 - swir) / (b03 + swir + 1e-6),
        "water_score": water_score,
        "water_score_observed": water_score.copy(),
        "clear_mask": clear_mask,
        "nodata_mask": nodata_mask,
        "land_mask": land_mask,
    }

    baselines = build_multi_baseline_results(scene_inputs)

    assert len(baselines) == 6
    assert {item.key for item in baselines} == {
        "ndwi_otsu",
        "mndwi_otsu",
        "mndwi_otsu_matched_refine",
        "mndwi_fixed_zero",
        "awei_otsu",
        "awei_otsu_matched_refine",
    }
    independent_baselines = [
        item for item in baselines if item.family == "independent_binary_contour"
    ]
    assert all(item.result["shorelines"] for item in independent_baselines)


def test_multi_baseline_agreement_prefers_consensus_aligned_candidate():
    profile = {
        "transform": type(
            "Transform",
            (),
            {
                "__mul__": lambda self, xy: (float(xy[0]) * 10.0, float(xy[1]) * 10.0),
            },
        )(),
        "crs": "EPSG:32648",
    }
    baseline = MultiLineString([[(0.0, 800.0), (2000.0, 800.0)]])
    transects = create_perpendicular_transects(
        baseline.geoms[0],
        spacing_meters=50.0,
        length_meters=1200.0,
        crs=profile["crs"],
    )

    def _segment(y_m):
        y_px = y_m / 10.0
        return [np.array([[0.0, y_px], [200.0, y_px]], dtype=np.float32)]

    candidate = {"shorelines": _segment(800.0)}
    def _baseline(key, label, y_m):
        return type(
            "Baseline",
            (),
            {
                "key": key,
                "label": label,
                "family": "independent_binary_contour",
                "postprocess_level": "raw",
                "threshold": 0.0,
                "threshold_mode": "fixed",
                "eligible_for_consensus": True,
                "result": {"shorelines": _segment(y_m)},
            },
        )()

    baseline_results = [
        _baseline("b1", "Baseline 1", 790.0),
        _baseline("b2", "Baseline 2", 800.0),
        _baseline("b3", "Baseline 3", 810.0),
    ]

    metrics = compute_multi_baseline_agreement(
        candidate,
        baseline_results,
        profile=profile,
        transects_gdf=transects,
    )

    proposed = next(row for row in metrics["rows"] if row["method_key"] == "proposed_full_pipeline")
    assert metrics["available"]
    assert metrics["baseline_count"] == 3
    assert proposed["mean_distance_to_consensus_m"] <= 1.0


def test_cloud_edge_noise_filter_drops_short_segments_next_to_clouds():
    exclusion_mask = np.zeros((80, 120), dtype=bool)
    exclusion_mask[20:60, 50:70] = True
    near_cloud = np.array([[70.0, float(row)] for row in range(25, 65)], dtype=np.float32)
    open_coast = np.array([[10.0, float(row)] for row in range(10, 75)], dtype=np.float32)

    filtered, metadata = _filter_cloud_edge_noise(
        [near_cloud, open_coast],
        exclusion_mask,
        config={
            "enabled": True,
            "max_segment_points": 80,
            "edge_distance_px": 3.0,
            "min_edge_ratio": 0.4,
        },
    )

    assert metadata["dropped_segments"] == 1
    assert len(filtered) == 1
    assert np.array_equal(filtered[0], open_coast)


def test_method_suite_reconstructs_water_score_only(monkeypatch):
    monkeypatch.setattr(
        "src.water_detection.orchestrator.run_awei_water_detection",
        lambda scene_inputs, upsample=1: {
            "method": "awei",
            "shorelines": [],
            "display_field": scene_inputs["water_score"],
        },
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.run_reconstructed_water_detection",
        lambda **kwargs: {
            "method": kwargs["method_name"],
            "shorelines": [],
            "display_field": kwargs["scene_inputs"]["water_score"],
        },
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_timestamp",
        lambda safe_path: None,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_location",
        lambda profile: (0.0, 0.0),
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.detect_shoreline_gap_regions",
        lambda water_mask, clear_mask: {"gap_mask": np.zeros_like(water_mask, dtype=bool)},
    )

    scene_inputs = {
        "water_score": np.zeros((8, 8), dtype=np.float32),
        "clear_mask": np.zeros((8, 8), dtype=bool),
        "profile": {"width": 8, "height": 8},
    }

    results = run_method_suite(
        scene_inputs,
        enable_reconstruction=True,
        safe_path="S2A_MSIL2A_20240101T000000_N0000_R000_T00XXX_20240101T000000.SAFE",
        reconstruction_config={"dem_weight": 0.0},
    )

    assert set(results) == {
        "awei",
        "awei_reconstructed",
    }


def test_run_method_suite_refines_temporal_water_score_candidate(monkeypatch):
    baseline = np.column_stack(
        [
            np.linspace(5.0, 75.0, 700, dtype=np.float32),
            np.full(700, 20.0, dtype=np.float32),
        ]
    )

    def fake_water_score(scene_inputs, upsample=1):
        return {
            "method": "awei",
            "shorelines": [baseline],
            "display_field": scene_inputs["water_score"],
            "display_label": "AWEI Water Score Map",
            "display_range": (0.0, 1.0),
            "title": "AWEI Water-Index Workflow",
            "postprocess": {},
        }

    def fake_temporal_guide(results, scene_inputs, reference_result=None, **kwargs):
        target_method = kwargs.get("target_method") or "awei"
        updated = dict(results[target_method])
        postprocess = dict(updated.get("postprocess") or {})
        metadata_key = kwargs.get("metadata_key", "temporal_reference_guide")
        postprocess[metadata_key] = {
            "applied": True,
            "output_segments": len(updated.get("shorelines", [])),
        }
        updated["postprocess"] = postprocess
        results = dict(results)
        results[target_method] = updated
        return results

    def fake_refine(shorelines, **kwargs):
        return {
            "shorelines": [np.asarray(shorelines[0], dtype=np.float32)[:10]],
            "metadata": {
                "applied": True,
                "output_segments": 1,
            },
        }

    monkeypatch.setattr(
        "src.water_detection.orchestrator.run_awei_water_detection",
        fake_water_score,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator._apply_temporal_reference_guide",
        fake_temporal_guide,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.refine_shorelines",
        fake_refine,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_timestamp",
        lambda safe_path: None,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_location",
        lambda profile: (0.0, 0.0),
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.validate_tide_data",
        lambda timestamp, location, method="pyTMD": {
            "valid": True,
            "tide_level": 0.2,
            "warning": None,
        },
    )

    scene_inputs = {
        "water_score": np.zeros((80, 80), dtype=np.float32),
        "clear_mask": np.ones((80, 80), dtype=bool),
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [baseline.copy()],
    }

    results = run_method_suite(
        scene_inputs,
        enable_reconstruction=False,
        safe_path="S2A_MSIL2A_20240101T000000_N0000_R000_T00XXX_20240101T000000.SAFE",
        temporal_reference_result=reference_result,
        shoreline_refinement_config={"enabled": True},
    )

    temporal = results["awei_temporal"]
    refinement = temporal["postprocess"]["shoreline_refinement"]
    assert refinement["applied"]
    assert temporal["postprocess"]["final_output_segments"] == 1


def test_run_method_suite_uses_classic_reconstruction_by_default(monkeypatch):
    baseline = np.array([[5.0, 20.0], [75.0, 20.0]], dtype=np.float32)
    temporal = {
        "method": "awei_temporal",
        "shorelines": [baseline + np.array([0.0, 1.0], dtype=np.float32)],
        "display_field": np.zeros((80, 80), dtype=np.float32),
        "display_label": "Temporal-guided AWEI Water Score Map",
        "display_range": (0.0, 1.0),
        "title": "AWEI Water-Index Workflow + Temporal reference morphology",
        "postprocess": {"temporal_reference_guide": {"applied": True}},
    }
    called = {"classic": False}

    monkeypatch.setattr(
        "src.water_detection.orchestrator.run_awei_water_detection",
        lambda scene_inputs, upsample=1: {
            "method": "awei",
            "shorelines": [baseline],
            "display_field": scene_inputs["water_score"],
            "display_label": "AWEI Water Score Map",
            "display_range": (0.0, 1.0),
            "title": "AWEI Water-Index Workflow",
            "postprocess": {},
        },
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator._build_temporal_water_score_candidate",
        lambda *args, **kwargs: temporal,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_timestamp",
        lambda safe_path: None,
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.infer_scene_location",
        lambda profile: (0.0, 0.0),
    )
    monkeypatch.setattr(
        "src.water_detection.orchestrator.detect_shoreline_gap_regions",
        lambda water_mask, clear_mask: {"gap_mask": np.zeros_like(water_mask, dtype=bool)},
    )

    def fake_reconstruction(**kwargs):
        called["classic"] = True
        return {
            "method": "awei_reconstructed",
            "shorelines": [baseline + np.array([0.0, 2.0], dtype=np.float32)],
            "display_field": kwargs["source_field"],
            "display_label": kwargs["display_label"],
            "display_range": (0.0, 1.0),
            "title": kwargs["title_prefix"],
            "reconstruction": {"high_uncertainty": False},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
            "reconstruction_mode": "classic_cloud_reconstruction",
        }

    monkeypatch.setattr(
        "src.water_detection.orchestrator.run_reconstructed_water_detection",
        fake_reconstruction,
    )

    scene_inputs = {
        "water_score": np.zeros((80, 80), dtype=np.float32),
        "clear_mask": np.zeros((80, 80), dtype=bool),
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }

    results = run_method_suite(
        scene_inputs,
        enable_reconstruction=True,
        safe_path="S2A_MSIL2A_20240101T000000_N0000_R000_T00XXX_20240101T000000.SAFE",
        reconstruction_config={"dem_weight": 0.0},
    )

    assert called["classic"]
    assert results["awei_reconstructed"]["reconstruction_mode"] == "classic_cloud_reconstruction"


def test_slope_penalty_only_hits_steep_high_terrain():
    slope_deg = np.array([[30.0, 30.0], [10.0, 25.0]], dtype=np.float32)
    elevation = np.array([[15.0, 2.0], [15.0, 15.0]], dtype=np.float32)

    penalty = compute_slope_logit_penalty(
        slope_deg,
        elevation=elevation,
        weight=0.5,
        slope_threshold_deg=18.0,
        elevation_threshold_m=8.0,
        max_penalty=4.0,
        slope_in_degrees=True,
    )
    assert penalty[0, 0] > 0.0
    assert penalty[0, 1] == 0.0
    assert penalty[1, 0] == 0.0
    assert penalty[1, 1] > 0.0


def test_tidal_datum_correction_moves_high_tide_shoreline_seaward():
    shoreline = [np.array([[40.0, 49.0], [60.0, 49.0], [80.0, 49.0]], dtype=np.float32)]
    dem = np.zeros((120, 120), dtype=np.float32)
    for row in range(dem.shape[0]):
        dem[row, :] = (row - 50) * 0.1

    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    corrected = apply_tidal_datum_correction(
        shoreline,
        dem_data=dem,
        profile=profile,
        tide_level=1.0,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
    )

    shifted = corrected["shorelines"][0]
    assert corrected["metadata"]["applied"]
    assert corrected["metadata"]["morphological_warping"]["enabled"]
    assert not corrected["metadata"]["morphological_warping"]["translation_only"]
    assert corrected["metadata"]["mean_abs_shift_m"] > 0.0
    assert np.all(shifted[:, 1] < shoreline[0][:, 1])


def test_tidal_datum_correction_can_use_empirical_danang_beach_slope():
    shoreline = [np.array([[40.0, 49.0], [60.0, 49.0], [80.0, 49.0]], dtype=np.float32)]
    dem = np.zeros((120, 120), dtype=np.float32)
    for row in range(dem.shape[0]):
        dem[row, :] = (row - 50) * 0.10

    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    corrected = apply_tidal_datum_correction(
        shoreline,
        dem_data=dem,
        profile=profile,
        tide_level=1.0,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        slope_source="fixed",
        beach_slope_percent=2.25,
    )

    metadata = corrected["metadata"]
    assert metadata["applied"]
    assert metadata["beach_slope_source"] == "fixed"
    assert metadata["configured_beach_slope_percent"] == 2.25
    assert metadata["morphological_warping"]["uses_dem_slope_for_shift"] is False
    assert np.isclose(metadata["mean_local_slope_percent"], 2.25)
    assert np.isclose(metadata["mean_theoretical_shift_m"], 1.0 / 0.0225)


def test_tidal_datum_correction_smooths_sawtooth_shift_profile():
    shoreline = [np.array([[float(col), 50.0] for col in range(10, 90)], dtype=np.float32)]
    dem = np.zeros((120, 120), dtype=np.float32)
    for col in range(dem.shape[1]):
        slope_coeff = 0.02 if col % 2 == 0 else 0.20
        for row in range(dem.shape[0]):
            dem[row, col] = (row - 50) * slope_coeff

    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    raw = apply_tidal_datum_correction(
        shoreline,
        dem_data=dem,
        profile=profile,
        tide_level=1.0,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        shift_smoothing_sigma_vertices=0.0,
    )
    smoothed = apply_tidal_datum_correction(
        shoreline,
        dem_data=dem,
        profile=profile,
        tide_level=1.0,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        shift_smoothing_sigma_vertices=3.0,
    )

    raw_shift = raw["shorelines"][0][:, 1] - shoreline[0][:, 1]
    smoothed_shift = smoothed["shorelines"][0][:, 1] - shoreline[0][:, 1]

    assert smoothed["metadata"]["shift_profile_smoothed"]
    assert np.std(np.diff(smoothed_shift)) < np.std(np.diff(raw_shift))


def test_tidal_datum_correction_records_robust_slope_window_metadata():
    shoreline = [np.array([[float(col), 50.0] for col in range(20, 80)], dtype=np.float32)]
    dem = np.zeros((120, 120), dtype=np.float32)
    for col in range(dem.shape[1]):
        slope_coeff = 0.02 if col == 50 else 0.10
        for row in range(dem.shape[0]):
            dem[row, col] = (row - 50) * slope_coeff

    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    corrected = apply_tidal_datum_correction(
        shoreline,
        dem_data=dem,
        profile=profile,
        tide_level=1.0,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        robust_slope_window_px=2,
        robust_slope_percentile=50.0,
    )

    metadata = corrected["metadata"]
    assert metadata["applied"]
    assert metadata["robust_slope_window_px"] == 2.0
    assert metadata["morphological_warping"]["uses_robust_slope_window"]
    assert metadata["mean_slope_sample_count"] > 1.0


def test_tidal_level_normalization_aligns_reference_to_target_tide():
    shoreline = [np.array([[40.0, 49.0], [60.0, 49.0], [80.0, 49.0]], dtype=np.float32)]
    dem = np.zeros((120, 120), dtype=np.float32)
    for row in range(dem.shape[0]):
        dem[row, :] = (row - 50) * 0.1

    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    normalized = apply_tidal_level_normalization(
        shoreline,
        dem_data=dem,
        profile=profile,
        source_level_m=1.0,
        target_level_m=0.4,
        normalization_stage="reference_to_target_tide",
        normalization_target_label="target scene water level",
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
    )

    shifted = normalized["shorelines"][0]
    assert normalized["metadata"]["applied"]
    assert normalized["metadata"]["normalization_stage"] == "reference_to_target_tide"
    assert normalized["metadata"]["geometry_compatible"]
    assert np.isclose(normalized["metadata"]["water_level_delta_m"], 0.6)
    assert np.all(shifted[:, 1] < shoreline[0][:, 1])


def test_refine_shorelines_merges_short_cloud_gap_segments():
    shorelines = [
        np.array([[10.0, 50.0], [20.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[36.0, 50.0], [46.0, 50.0], [56.0, 50.0]], dtype=np.float32),
    ]
    cloud_mask = np.zeros((100, 100), dtype=bool)
    cloud_mask[48:53, 29:38] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    refined = refine_shorelines(
        shorelines,
        profile=profile,
        cloud_mask=cloud_mask,
        simplify_tolerance_px=0.0,
        smoothing_sigma=0.0,
        min_points=100,
        max_join_gap_m=80.0,
        max_join_angle_deg=20.0,
        min_cloud_bridge_ratio=0.5,
        bridge_step_px=1.0,
    )

    assert refined["metadata"]["merged_pairs"] == 1
    assert len(refined["shorelines"]) == 1


def test_refine_shorelines_skips_clear_gap_segments():
    shorelines = [
        np.array([[10.0, 50.0], [20.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[36.0, 50.0], [46.0, 50.0], [56.0, 50.0]], dtype=np.float32),
    ]
    cloud_mask = np.zeros((100, 100), dtype=bool)
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    refined = refine_shorelines(
        shorelines,
        profile=profile,
        cloud_mask=cloud_mask,
        simplify_tolerance_px=0.0,
        smoothing_sigma=0.0,
        min_points=100,
        max_join_gap_m=80.0,
        max_join_angle_deg=20.0,
        min_cloud_bridge_ratio=0.5,
        bridge_step_px=1.0,
    )

    assert refined["metadata"]["merged_pairs"] == 0
    assert len(refined["shorelines"]) == 2


def test_guided_bridge_uses_cloudy_guide_path_to_connect_segments():
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[80.0, 50.0], [100.0, 50.0]], dtype=np.float32),
    ]
    guide = [np.array([[30.0, 50.0], [55.0, 62.0], [80.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((120, 120), dtype=bool)
    cloud_mask[45:70, 28:83] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    bridged = _bridge_shorelines_with_guide(
        shorelines,
        guide,
        cloud_mask=cloud_mask,
        profile=profile,
        max_endpoint_distance_m=30.0,
        max_bridge_length_m=800.0,
        min_cloud_bridge_ratio=0.5,
    )

    assert bridged["metadata"]["applied"]
    assert bridged["metadata"]["merged_pairs"] == 1
    assert len(bridged["shorelines"]) == 1


def test_guided_bridge_rejects_clear_land_path_without_observed_support():
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[80.0, 50.0], [100.0, 50.0]], dtype=np.float32),
    ]
    guide = [np.array([[30.0, 50.0], [55.0, 62.0], [80.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((120, 120), dtype=bool)
    cloud_mask[55:65, 48:62] = True
    clear_support_mask = np.zeros_like(cloud_mask)
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    bridged = _bridge_shorelines_with_guide(
        shorelines,
        guide,
        cloud_mask=cloud_mask,
        clear_support_mask=clear_support_mask,
        profile=profile,
        max_endpoint_distance_m=30.0,
        max_bridge_length_m=800.0,
        min_cloud_bridge_ratio=0.05,
        max_unsupported_clear_ratio=0.20,
    )

    assert not bridged["metadata"]["applied"]
    assert bridged["metadata"]["dropped_unsupported_clear_bridges"] > 0
    assert len(bridged["shorelines"]) == 2


def test_guided_bridge_accepts_clear_path_with_observed_support():
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[80.0, 50.0], [100.0, 50.0]], dtype=np.float32),
    ]
    guide = [np.array([[30.0, 50.0], [55.0, 62.0], [80.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((120, 120), dtype=bool)
    cloud_mask[55:65, 48:62] = True
    clear_support_mask = np.ones_like(cloud_mask)
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    bridged = _bridge_shorelines_with_guide(
        shorelines,
        guide,
        cloud_mask=cloud_mask,
        clear_support_mask=clear_support_mask,
        profile=profile,
        max_endpoint_distance_m=30.0,
        max_bridge_length_m=800.0,
        min_cloud_bridge_ratio=0.05,
        max_unsupported_clear_ratio=0.20,
    )

    assert bridged["metadata"]["applied"]
    assert bridged["metadata"]["merged_pairs"] == 1
    assert len(bridged["shorelines"]) == 1


def test_final_temporal_gap_bridge_uses_cloud_influence_buffer():
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[80.0, 50.0], [100.0, 50.0]], dtype=np.float32),
    ]
    guide = [np.array([[30.0, 50.0], [55.0, 50.0], [80.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((120, 120), dtype=bool)
    cloud_mask[50, 55] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }
    result = {
        "method": "awei_temporal",
        "shorelines": shorelines,
        "display_field": np.zeros((120, 120), dtype=np.float32),
        "postprocess": {},
    }
    scene_inputs = {
        "clear_mask": ~cloud_mask,
        "water_score": np.zeros((120, 120), dtype=np.float32),
        "profile": profile,
    }
    reference_result = {"method": "awei", "shorelines": guide}

    bridged = _apply_final_temporal_gap_bridge(
        result,
        scene_inputs,
        reference_result,
    )

    metadata = bridged["postprocess"]["final_temporal_gap_bridge"]
    assert metadata["applied"]
    assert metadata["merged_pairs"] == 1
    assert metadata["cloud_influence_buffer_px"] == 18
    assert len(bridged["shorelines"]) == 1


def test_final_temporal_gap_bridge_uses_tide_normalized_guide(monkeypatch):
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[80.0, 50.0], [100.0, 50.0]], dtype=np.float32),
    ]
    raw_guide = [np.array([[30.0, 210.0], [55.0, 210.0], [80.0, 210.0]], dtype=np.float32)]
    normalized_guide = [np.array([[30.0, 50.0], [55.0, 50.0], [80.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((120, 120), dtype=bool)
    cloud_mask[45:56, 28:83] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }
    result = {
        "method": "awei_temporal",
        "shorelines": shorelines,
        "display_field": np.zeros((120, 120), dtype=np.float32),
        "postprocess": {},
    }
    scene_inputs = {
        "clear_mask": ~cloud_mask,
        "water_score": np.zeros((120, 120), dtype=np.float32),
        "profile": profile,
    }
    reference_result = {"method": "awei", "shorelines": raw_guide}

    def fake_normalize(reference_result, scene_inputs, reference_metadata, datum_correction_config=None):
        return (
            {**reference_result, "shorelines": normalized_guide},
            {"enabled": True, "applied": True, "mean_abs_shift_m": 12.0},
        )

    monkeypatch.setattr(
        "src.water_detection.orchestrator._normalize_reference_result_to_target_tide",
        fake_normalize,
    )

    bridged = _apply_final_temporal_gap_bridge(
        result,
        scene_inputs,
        reference_result,
        temporal_reference_metadata={"target_tide_level_m": 1.0, "tide_level_m": 0.4},
        datum_correction_config={"reference_tide_normalization_enabled": True},
    )

    metadata = bridged["postprocess"]["final_temporal_gap_bridge"]
    assert metadata["applied"]
    assert metadata["guide_tide_normalization"]["applied"]
    assert len(bridged["shorelines"]) == 1


def test_temporal_water_score_candidate_bridges_short_connector_before_pruning(monkeypatch):
    left = np.column_stack(
        [np.linspace(10.0, 100.0, 720), np.full(720, 50.0)]
    ).astype(np.float32)
    connector = np.column_stack(
        [np.linspace(550.0, 600.0, 120), np.full(120, 50.0)]
    ).astype(np.float32)
    right = np.column_stack(
        [np.linspace(1050.0, 1120.0, 720), np.full(720, 50.0)]
    ).astype(np.float32)
    guide = [
        np.column_stack(
            [np.linspace(100.0, 1050.0, 951), np.full(951, 50.0)]
        ).astype(np.float32)
    ]
    cloud_mask = np.zeros((120, 1200), dtype=bool)
    cloud_mask[45:56, 90:1060] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }
    scene_inputs = {
        "clear_mask": ~cloud_mask,
        "water_score": np.zeros((120, 1200), dtype=np.float32),
        "profile": profile,
        "datum_correction_config": {"reference_tide_normalization_enabled": False},
    }
    water_score_result = {
        "method": "awei",
        "shorelines": [left, right],
        "display_field": np.zeros((120, 1200), dtype=np.float32),
        "postprocess": {},
    }
    reference_result = {"method": "awei", "shorelines": guide}

    def fake_apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        **kwargs,
    ):
        guided = dict(results["awei"])
        guided["shorelines"] = [left, connector, right]
        guided["postprocess"] = {
            "temporal_reference_guide": {
                "applied": True,
                "supplement_segments": 1,
            }
        }
        return {"awei": guided}

    monkeypatch.setattr(
        "src.water_detection.orchestrator._apply_temporal_reference_guide",
        fake_apply_temporal_reference_guide,
    )

    temporal = _build_temporal_water_score_candidate(
        scene_inputs,
        water_score_result,
        reference_result,
    )

    assert temporal is not None
    assert len(temporal["shorelines"]) == 1
    assert temporal["postprocess"]["final_temporal_gap_bridge"]["merged_pairs"] == 2
    assert temporal["postprocess"]["short_branch_pruning"]["dropped_segments"] == 0


def test_cloud_loop_regularization_collapses_near_closed_cloud_spur():
    prefix = np.array([[5.0, 50.0], [20.0, 50.0], [35.0, 50.0]], dtype=np.float32)
    outward = np.column_stack(
        [
            np.linspace(35.0, 80.0, 18),
            np.linspace(50.0, 18.0, 18),
        ]
    ).astype(np.float32)
    return_path = np.column_stack(
        [
            np.linspace(80.0, 37.0, 18),
            np.linspace(18.0, 52.0, 18),
        ]
    ).astype(np.float32)
    suffix = np.array([[48.0, 56.0], [65.0, 60.0]], dtype=np.float32)
    shoreline = np.vstack([prefix, outward[1:], return_path[1:], suffix])
    clear_mask = np.ones((120, 120), dtype=bool)
    clear_mask[10:70, 30:90] = False
    result = {"shorelines": [shoreline], "postprocess": {}}

    regularized = _regularize_cloud_near_closed_loops(
        result,
        {"clear_mask": clear_mask},
        min_path_length_px=40.0,
        min_lateral_excursion_px=12.0,
    )

    metadata = regularized["postprocess"]["cloud_loop_regularization"]
    assert metadata["applied"]
    assert metadata["regularized_loops"] == 1
    assert len(regularized["shorelines"][0]) < len(shoreline)


def test_cloud_loop_regularization_keeps_clear_supported_bay():
    shoreline = np.array(
        [
            [5.0, 50.0],
            [20.0, 50.0],
            [35.0, 50.0],
            [55.0, 25.0],
            [80.0, 18.0],
            [102.0, 28.0],
            [120.0, 50.0],
            [135.0, 58.0],
        ],
        dtype=np.float32,
    )
    result = {"shorelines": [shoreline], "postprocess": {}}

    regularized = _regularize_cloud_near_closed_loops(
        result,
        {"clear_mask": np.ones((160, 160), dtype=bool)},
        min_path_length_px=20.0,
        min_lateral_excursion_px=8.0,
    )

    metadata = regularized.get("postprocess", {}).get("cloud_loop_regularization")
    assert metadata is None
    assert np.array_equal(regularized["shorelines"][0], shoreline)


def test_cloud_reference_detour_regularization_replaces_reference_supported_detour():
    shoreline = np.vstack(
        [
            np.array([[10.0, 50.0], [25.0, 50.0], [40.0, 50.0]], dtype=np.float32),
            np.column_stack([np.linspace(40.0, 80.0, 18), np.linspace(50.0, 18.0, 18)]).astype(np.float32)[1:],
            np.column_stack([np.linspace(80.0, 120.0, 18), np.linspace(18.0, 50.0, 18)]).astype(np.float32)[1:],
            np.array([[135.0, 50.0], [150.0, 50.0]], dtype=np.float32),
        ]
    )
    reference = {
        "method": "awei",
        "shorelines": [np.array([[40.0, 50.0], [80.0, 50.0], [120.0, 50.0]], dtype=np.float32)],
    }
    clear_mask = np.ones((120, 180), dtype=bool)
    clear_mask[10:70, 30:130] = False
    result = {"shorelines": [shoreline], "postprocess": {}}

    regularized = _regularize_cloud_reference_detours(
        result,
        {"clear_mask": clear_mask},
        reference,
        cloud_buffer_px=0,
        min_path_length_ratio=1.1,
        min_mean_reference_distance_px=6.0,
    )

    metadata = regularized["postprocess"]["cloud_reference_detour_regularization"]
    updated = regularized["shorelines"][0]
    assert metadata["applied"]
    assert metadata["corrected_detours"] == 1
    assert np.min(np.abs(updated[:, 1] - 50.0)) < 1.0
    assert np.min(updated[:, 1]) > 40.0


def test_cloud_reference_detour_regularization_keeps_unclouded_detour():
    shoreline = np.array(
        [[10.0, 50.0], [40.0, 50.0], [80.0, 18.0], [120.0, 50.0], [150.0, 50.0]],
        dtype=np.float32,
    )
    reference = {
        "method": "awei",
        "shorelines": [np.array([[40.0, 50.0], [80.0, 50.0], [120.0, 50.0]], dtype=np.float32)],
    }
    result = {"shorelines": [shoreline], "postprocess": {}}

    regularized = _regularize_cloud_reference_detours(
        result,
        {"clear_mask": np.ones((120, 180), dtype=bool)},
        reference,
    )

    assert "cloud_reference_detour_regularization" not in regularized.get("postprocess", {})
    assert np.array_equal(regularized["shorelines"][0], shoreline)


def test_guided_bridge_rejects_long_guide_path():
    shorelines = [
        np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
        np.array([[1530.0, 50.0], [1550.0, 50.0]], dtype=np.float32),
    ]
    guide = [np.array([[30.0, 50.0], [780.0, 80.0], [1530.0, 50.0]], dtype=np.float32)]
    cloud_mask = np.zeros((160, 1600), dtype=bool)
    cloud_mask[40:90, 25:1535] = True
    profile = {
        "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
    }

    bridged = _bridge_shorelines_with_guide(
        shorelines,
        guide,
        cloud_mask=cloud_mask,
        profile=profile,
        max_endpoint_distance_m=30.0,
        min_cloud_bridge_ratio=0.5,
    )

    assert not bridged["metadata"]["applied"]
    assert bridged["metadata"]["max_bridge_length_m"] == 3000.0
    assert len(bridged["shorelines"]) == 2


def test_temporal_reference_guide_bridges_reconstructed_cloud_gap():
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [
                np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32),
                np.array([[280.0, 50.0], [300.0, 50.0]], dtype=np.float32),
            ],
            "display_field": np.zeros((160, 360), dtype=np.float32),
            "postprocess": {"shoreline_refinement": {"output_segments": 2}},
        },
    }
    bridge_mask = np.zeros((160, 360), dtype=bool)
    bridge_mask[40:90, 25:285] = True
    scene_inputs = {
        "clear_mask": ~bridge_mask,
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array([[30.0, 50.0], [155.0, 80.0], [280.0, 50.0]], dtype=np.float32)
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        reference_metadata={"scene_id": "reference-scene"},
        max_endpoint_distance_m=30.0,
        max_bridge_length_m=3000.0,
        min_cloud_bridge_ratio=0.5,
    )

    reconstructed = guided["awei_reconstructed"]
    metadata = reconstructed["postprocess"]["temporal_reference_guide"]
    assert metadata["applied"]
    assert metadata["bridge"]["merged_pairs"] == 1
    assert metadata["reference"]["scene_id"] == "reference-scene"
    assert len(reconstructed["shorelines"]) == 1


def test_temporal_reference_guide_does_not_supplement_clear_missing_segment_by_default():
    display_field = np.zeros((120, 240), dtype=np.float32)
    display_field[51:, :] = 1.0
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "display_field": display_field,
            "postprocess": {},
        },
    }
    scene_inputs = {
        "clear_mask": np.ones_like(display_field, dtype=bool),
        "water_score": display_field,
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[120.0, 50.0], [130.0, 50.0], [140.0, 50.0], [150.0, 50.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        supplement_min_points=3,
        missing_distance_px=25.0,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert not metadata["applied"]
    assert metadata["supplement_segments"] == 0
    assert metadata["clear_transition_supplement_segments"] == 0
    assert len(guided["awei_reconstructed"]["shorelines"]) == 1


def test_temporal_reference_guide_supplements_cloud_missing_segment():
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "display_field": np.zeros((120, 240), dtype=np.float32),
            "postprocess": {},
        },
    }
    cloud_mask = np.zeros((120, 240), dtype=bool)
    cloud_mask[45:56, 110:161] = True
    scene_inputs = {
        "clear_mask": ~cloud_mask,
        "water_score": np.zeros((120, 240), dtype=np.float32),
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[120.0, 50.0], [130.0, 50.0], [140.0, 50.0], [150.0, 50.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        supplement_min_points=3,
        missing_distance_px=25.0,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert metadata["applied"]
    assert metadata["supplement_segments"] == 1
    assert metadata["cloud_supplement_segments"] == 1
    assert metadata["clear_transition_supplement_segments"] == 0
    assert len(guided["awei_reconstructed"]["shorelines"]) == 2


def test_temporal_reference_guide_clear_supplement_uses_openness_filter():
    display_field = np.zeros((120, 240), dtype=np.float32)
    display_field[:, 118:123] = 1.0
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "display_field": display_field,
            "postprocess": {},
        },
    }
    scene_inputs = {
        "clear_mask": np.ones_like(display_field, dtype=bool),
        "water_score": display_field,
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[118.0, 30.0], [118.0, 50.0], [118.0, 70.0], [118.0, 90.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        allow_clear_supplement=True,
        supplement_min_points=3,
        missing_distance_px=25.0,
        clear_supplement_openness_radius_px=18,
        clear_supplement_min_mean_water_fraction=0.28,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert not metadata["applied"]
    assert metadata["supplement_segments"] == 0
    assert metadata["dropped_low_openness_clear_supplement_segments"] == 1
    assert len(guided["awei_reconstructed"]["shorelines"]) == 1


def test_temporal_reference_guide_clear_supplement_is_not_column_limited():
    display_field = np.zeros((120, 320), dtype=np.float32)
    display_field[51:, :] = 1.0
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "display_field": display_field,
            "postprocess": {},
        },
    }
    scene_inputs = {
        "clear_mask": np.ones_like(display_field, dtype=bool),
        "water_score": display_field,
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[240.0, 50.0], [250.0, 50.0], [260.0, 50.0], [270.0, 50.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        allow_clear_supplement=True,
        supplement_min_points=3,
        missing_distance_px=25.0,
        max_supplement_anchor_distance_m=3000.0,
        clear_supplement_openness_radius_px=18,
        clear_supplement_min_mean_water_fraction=0.28,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert metadata["applied"]
    assert metadata["supplement_segments"] == 1
    assert metadata["clear_transition_supplement_segments"] == 1
    assert len(guided["awei_reconstructed"]["shorelines"]) == 2


def test_temporal_reference_guide_normalizes_reference_before_large_tide_backfill():
    display_field = np.zeros((120, 240), dtype=np.float32)
    display_field[51:, :] = 1.0
    dem = np.zeros((120, 240), dtype=np.float32)
    for row in range(dem.shape[0]):
        dem[row, :] = (row - 50) * 0.1
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "display_field": display_field,
            "postprocess": {},
        },
    }
    scene_inputs = {
        "clear_mask": np.ones_like(display_field, dtype=bool),
        "water_score": display_field,
        "dem_data": dem,
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[120.0, 50.0], [130.0, 50.0], [140.0, 50.0], [150.0, 50.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        reference_metadata={
            "target_tide_level_m": 0.3,
            "target_tide_valid": True,
            "tide_level_m": -0.3,
            "tide_valid": True,
            "tide_method": "pyTMD",
        },
        allow_clear_supplement=True,
        supplement_min_points=3,
        missing_distance_px=25.0,
        max_reference_tide_delta_m=0.5,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert metadata["applied"]
    assert metadata["allow_clear_supplement"]
    assert metadata["tidal_dynamics"]["compatible"]
    assert metadata["reference_tide_normalization"]["applied"]
    assert np.isclose(metadata["tidal_dynamics"]["tide_delta_abs_m"], 0.6)
    assert metadata["supplement_segments"] == 1


def test_temporal_reference_guide_bridges_after_cloud_supplement():
    results = {
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [30.0, 50.0]], dtype=np.float32)],
            "display_field": np.zeros((120, 180), dtype=np.float32),
            "postprocess": {},
        },
    }
    cloud_mask = np.zeros((120, 180), dtype=bool)
    cloud_mask[45:56, 34:91] = True
    scene_inputs = {
        "clear_mask": ~cloud_mask,
        "water_score": np.zeros((120, 180), dtype=np.float32),
        "profile": {
            "transform": type("Transform", (), {"a": 10.0, "b": 0.0, "d": 0.0, "e": -10.0})(),
        },
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.array(
                [[30.0, 50.0], [40.0, 50.0], [60.0, 50.0], [90.0, 50.0]],
                dtype=np.float32,
            )
        ],
    }

    guided = _apply_temporal_reference_guide(
        results,
        scene_inputs,
        reference_result,
        supplement_min_points=3,
        missing_distance_px=5.0,
        max_supplement_anchor_distance_m=800.0,
        cloud_influence_buffer_px=3,
        post_supplement_max_bridge_length_m=900.0,
        post_supplement_min_cloud_ratio=0.05,
    )

    metadata = guided["awei_reconstructed"]["postprocess"]["temporal_reference_guide"]
    assert metadata["post_supplement_bridge"]["applied"]
    assert metadata["post_supplement_bridge"]["merged_pairs"] == 1
    assert len(guided["awei_reconstructed"]["shorelines"]) == 1


def test_preserve_observed_clear_shoreline_adds_missing_baseline_segment():
    display_field = np.zeros((120, 240), dtype=np.float32)
    display_field[:, 90:] = 1.0
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [
                np.array(
                    [[90.0, 30.0], [90.0, 50.0], [90.0, 70.0], [90.0, 90.0]],
                    dtype=np.float32,
                )
            ],
            "display_field": display_field,
            "postprocess": {},
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "postprocess": {},
            "title": "Reconstructed",
        },
    }
    scene_inputs = {
        "clear_mask": np.ones((120, 240), dtype=bool),
    }

    preserved = _preserve_observed_clear_shorelines(
        results,
        scene_inputs,
        min_points=3,
        missing_distance_px=25.0,
        openness_radius_px=12,
        min_mean_water_fraction=0.28,
    )

    reconstructed = preserved["awei_reconstructed"]
    metadata = reconstructed["postprocess"]["observed_clear_preservation"]
    assert metadata["applied"]
    assert metadata["preserved_segments"] == 1
    assert len(reconstructed["shorelines"]) == 2


def test_preserve_observed_clear_shoreline_skips_near_duplicate_segment():
    baseline_segment = np.array([[10.0, 50.0], [20.0, 50.0], [30.0, 50.0]], dtype=np.float32)
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [baseline_segment],
            "display_field": np.ones((120, 240), dtype=np.float32),
            "postprocess": {},
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [baseline_segment.copy()],
            "postprocess": {},
            "title": "Reconstructed",
        },
    }
    scene_inputs = {
        "clear_mask": np.ones((120, 240), dtype=bool),
    }

    preserved = _preserve_observed_clear_shorelines(
        results,
        scene_inputs,
        min_points=3,
        missing_distance_px=25.0,
    )

    reconstructed = preserved["awei_reconstructed"]
    metadata = reconstructed["postprocess"]["observed_clear_preservation"]
    assert not metadata["applied"]
    assert metadata["preserved_segments"] == 0
    assert len(reconstructed["shorelines"]) == 1


def test_preserve_observed_clear_shoreline_drops_narrow_inland_water_segment():
    display_field = np.zeros((120, 240), dtype=np.float32)
    display_field[:, 118:123] = 1.0
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [
                np.array(
                    [[118.0, 30.0], [118.0, 50.0], [118.0, 70.0], [118.0, 90.0]],
                    dtype=np.float32,
                )
            ],
            "display_field": display_field,
            "postprocess": {},
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[10.0, 50.0], [20.0, 50.0]], dtype=np.float32)],
            "postprocess": {},
            "title": "Reconstructed",
        },
    }
    scene_inputs = {
        "clear_mask": np.ones((120, 240), dtype=bool),
    }

    preserved = _preserve_observed_clear_shorelines(
        results,
        scene_inputs,
        min_points=3,
        missing_distance_px=25.0,
        openness_radius_px=18,
        min_mean_water_fraction=0.28,
    )

    reconstructed = preserved["awei_reconstructed"]
    metadata = reconstructed["postprocess"]["observed_clear_preservation"]
    assert not metadata["applied"]
    assert metadata["preserved_segments"] == 0
    assert metadata["dropped_low_openness_segments"] == 1
    assert len(reconstructed["shorelines"]) == 1


def test_regularize_high_elevation_temporal_shoreline_snaps_to_coastal_dem_support():
    dem = np.zeros((40, 40), dtype=np.float32)
    dem[20, 20] = 80.0
    shoreline = [np.array([[18.0, 20.0], [20.0, 20.0], [22.0, 20.0]], dtype=np.float32)]
    result = {
        "method": "awei_temporal",
        "shorelines": shoreline,
        "postprocess": {},
    }

    regularized = _regularize_high_elevation_temporal_shoreline(
        result,
        {"dem_data": dem},
        max_elevation_m=25.0,
        max_snap_distance_px=4.0,
        smoothing_sigma=0.0,
    )

    metadata = regularized["postprocess"]["coastal_dem_regularization"]
    updated = regularized["shorelines"][0]
    rows = np.clip(np.rint(updated[:, 1]).astype(int), 0, dem.shape[0] - 1)
    cols = np.clip(np.rint(updated[:, 0]).astype(int), 0, dem.shape[1] - 1)

    assert metadata["applied"]
    assert metadata["high_points_after"] == 0
    assert np.all(dem[rows, cols] <= 25.0)


def test_select_recommended_shoreline_uses_canonical_water_score_without_temporal():
    baseline_shoreline = [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)]

    results = {
        "awei": {
            "method": "awei",
            "shorelines": baseline_shoreline,
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": baseline_shoreline,
            "reconstruction": {"high_uncertainty": True},
            "reconstruction_applied": False,
            "reconstruction_fallback_reason": "Rejected reconstruction with 253 segments (limit 24).",
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei"
    assert selection["selection_reason"] == "Selected awei as the canonical shoreline output."
    assert (
        selection["candidate_methods"]["awei_reconstructed"]["duplicate_of"]
        is None
    )


def test_select_recommended_shoreline_does_not_promote_reconstruction_output():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "reconstruction": {"high_uncertainty": False},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei"
    assert selection["candidate_methods"]["awei"]["selected"] is True
    assert selection["candidate_methods"]["awei_reconstructed"]["selected"] is False


def test_select_recommended_shoreline_prefers_temporal_water_score_candidate():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_temporal": {
            "method": "awei_temporal",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "postprocess": {
                "temporal_reference_guide": {
                    "applied": True,
                    "output_segments": 1,
                }
            },
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[0.0, 2.0], [10.0, 12.0]], dtype=np.float32)],
            "reconstruction": {"high_uncertainty": True},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei_temporal"
    assert "temporal reference guide" in selection["selection_reason"]


def test_select_recommended_shoreline_prefers_temporal_over_reconstruction():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_temporal": {
            "method": "awei_temporal",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "postprocess": {
                "temporal_reference_guide": {
                    "applied": True,
                    "output_segments": 1,
                }
            },
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[0.0, 2.0], [10.0, 12.0]], dtype=np.float32)],
            "reconstruction": {"high_uncertainty": False},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei_temporal"
    assert "tide-normalized temporal reference guide" in selection["selection_reason"]


def test_select_recommended_shoreline_accepts_temporal_cloud_bridge():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_temporal": {
            "method": "awei_temporal",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "postprocess": {
                "temporal_reference_guide": {
                    "applied": True,
                    "output_segments": 1,
                },
                "final_temporal_gap_bridge": {
                    "applied": True,
                    "max_bridge_length_used_m": 4800.0,
                    "mean_bridge_length_m": 2400.0,
                },
            },
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei_temporal"
    assert selection["candidate_methods"]["awei_temporal"]["selected"] is True


def test_select_recommended_shoreline_accepts_cloud_filled_temporal():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_temporal": {
            "method": "awei_temporal",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "postprocess": {
                "temporal_reference_guide": {
                    "applied": True,
                    "cloud_supplement_segments": 2,
                    "bridge": {"merged_pairs": 1},
                    "post_supplement_bridge": {"merged_pairs": 0},
                },
            },
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei_temporal"
    assert selection["candidate_methods"]["awei_temporal"]["selected"] is True


def test_select_recommended_shoreline_accepts_cleaned_cloud_temporal():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_temporal": {
            "method": "awei_temporal",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "postprocess": {
                "temporal_reference_guide": {
                    "applied": True,
                    "cloud_supplement_segments": 2,
                    "bridge": {"merged_pairs": 1},
                    "post_supplement_bridge": {"merged_pairs": 0},
                },
                "final_temporal_gap_bridge": {
                    "applied": True,
                    "max_bridge_length_used_m": 4800.0,
                    "mean_bridge_length_m": 2400.0,
                },
                "cloud_morphology_cleanup": {
                    "applied": True,
                    "output_segments": 1,
                    "cleaned_runs": 2,
                },
            },
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei_temporal"
    assert selection["candidate_methods"]["awei_temporal"]["selected"] is True


def test_select_recommended_shoreline_rejects_high_uncertainty_reconstruction():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "reconstruction": {"high_uncertainty": True},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei"
    assert selection["selection_reason"] == "Selected awei as the canonical shoreline output."


def test_select_recommended_shoreline_rejects_fragmented_reconstruction():
    baseline = [
        np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32),
        np.array([[20.0, 20.0], [30.0, 30.0]], dtype=np.float32),
    ]
    fragmented = [
        np.array([[float(idx), 0.0], [float(idx) + 0.5, 0.5]], dtype=np.float32)
        for idx in range(30)
    ]

    results = {
        "awei": {
            "method": "awei",
            "shorelines": baseline,
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": fragmented,
            "reconstruction": {"high_uncertainty": True},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
            "postprocess": {
                "shoreline_refinement": {
                    "input_segments": 90,
                    "output_segments": 30,
                }
            },
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei"
    assert selection["candidate_methods"]["awei_reconstructed"]["selected"] is False


def test_select_recommended_shoreline_uses_temporal_reference_output_for_fragmentation():
    results = {
        "awei": {
            "method": "awei",
            "shorelines": [
                np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32),
                np.array([[20.0, 20.0], [30.0, 30.0]], dtype=np.float32),
            ],
        },
        "awei_reconstructed": {
            "method": "awei_reconstructed",
            "shorelines": [np.array([[0.0, 1.0], [10.0, 11.0]], dtype=np.float32)],
            "reconstruction": {"high_uncertainty": True},
            "reconstruction_applied": True,
            "reconstruction_fallback_reason": None,
            "postprocess": {
                "shoreline_refinement": {
                    "input_segments": 90,
                    "output_segments": 30,
                },
                "temporal_reference_guide": {
                    "applied": True,
                    "output_segments": 1,
                },
            },
        },
    }

    selection = select_recommended_shoreline(results)

    assert selection["selected_method"] == "awei"
    assert selection["candidate_methods"]["awei_reconstructed"]["selected"] is False


def test_save_method_artifacts_summarizes_large_metadata_arrays(tmp_path, monkeypatch):
    monkeypatch.setattr("src.water_detection.orchestrator.plot_water_detection_overview", lambda *args, **kwargs: None)
    monkeypatch.setattr("src.water_detection.orchestrator.export_simple_viewer", lambda *args, **kwargs: None)

    scene_inputs = {
        "profile": {"transform": None},
        "vis_rgb": np.zeros((8, 8, 3), dtype=np.uint8),
        "clear_mask": np.ones((8, 8), dtype=bool),
        "land_mask": np.zeros((8, 8), dtype=bool),
        "dem_path": "dem.tif",
        "slope_penalty_applied": True,
        "slope_logit_config": {"weight": 0.5},
        "topography_warning": None,
    }
    gap_mask = np.ones((64, 64), dtype=bool)
    result = {
        "method": "awei_reconstructed",
        "shorelines": [np.array([[0.0, 0.0], [10.0, 10.0]], dtype=np.float32)],
        "display_field": np.zeros((8, 8), dtype=np.float32),
        "display_label": "Reconstructed AWEI Water Score Map",
        "display_range": (0.0, 1.0),
        "title": "Test",
        "reconstruction": {"confidence": 0.63, "high_uncertainty": True},
        "reconstruction_applied": True,
        "reconstruction_report": "Test report",
        "reconstruction_fallback_reason": None,
        "reconstruction_segment_filtering": {"kept_segments": 3},
        "reconstruction_gap_info": {
            "gap_mask": gap_mask,
            "gap_regions": [],
            "gap_sizes": np.array([16, 32], dtype=np.int32),
            "shoreline_endpoints": [],
        },
        "postprocess": {},
    }

    outputs = save_method_artifacts(scene_inputs, result, tmp_path, scene_id="scene-1")

    assert "shoreline" not in outputs
    metadata = json.loads(outputs["metadata"].read_text(encoding="utf-8"))
    gap_mask_payload = metadata["reconstruction_gap_info"]["gap_mask"]
    assert gap_mask_payload["type"] == "ndarray_summary"
    assert gap_mask_payload["shape"] == [64, 64]
    assert gap_mask_payload["true_count"] == 4096
    assert metadata["reconstruction_gap_info"]["gap_sizes"] == [16, 32]


def test_run_awei_water_detection_can_keep_masked_vertices():
    scene_inputs = {
        "water_score": np.array(
            [
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
            ],
            dtype=np.float32,
        ),
        "water_score_observed": np.array(
            [
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
                [0.1, 0.2, 0.8, 0.9],
            ],
            dtype=np.float32,
        ),
        "clear_mask": np.array(
            [
                [True, False, True, True],
                [True, False, True, True],
                [True, False, True, True],
                [True, False, True, True],
            ],
            dtype=bool,
        ),
        "nodata_mask": np.zeros((4, 4), dtype=bool),
        "land_mask": np.zeros((4, 4), dtype=bool),
    }

    observed = run_awei_water_detection(scene_inputs, exclude_masked_vertices=True)
    reference_like = run_awei_water_detection(scene_inputs, exclude_masked_vertices=False)

    observed_meta = observed["postprocess"]["cloud_exclusion"]
    reference_meta = reference_like["postprocess"]["cloud_exclusion"]

    assert observed_meta["vertex_exclusion_enabled"] is True
    assert observed_meta["excluded_pixels"] == 4
    assert reference_meta["vertex_exclusion_enabled"] is False
    assert reference_meta["excluded_pixels"] == 0
    assert reference_meta["applied"] is False


def test_regularize_cloud_reference_detours_allows_moderate_endpoint_offset():
    clear_mask = np.ones((120, 120), dtype=bool)
    clear_mask[20:90, 20:90] = False
    scene_inputs = {"clear_mask": clear_mask}
    xs = np.linspace(10.0, 92.0, 30, dtype=np.float32)

    result = {
        "shorelines": [
            np.column_stack(
                [
                    xs,
                    9.0 + 29.0 * np.sin(np.linspace(0.0, np.pi, xs.size, dtype=np.float32)),
                ]
            ).astype(np.float32)
        ],
        "postprocess": {},
    }
    reference_result = {
        "method": "awei",
        "shorelines": [
            np.column_stack([xs, np.full(xs.shape, 9.0, dtype=np.float32)]).astype(np.float32)
        ],
    }

    corrected = _regularize_cloud_reference_detours(result, scene_inputs, reference_result)
    metadata = corrected["postprocess"]["cloud_reference_detour_regularization"]

    assert metadata["applied"] is True
    assert metadata["corrected_detours"] == 1
    assert metadata["max_endpoint_distance_px"] == 40.0


def test_regularize_cloud_reference_detours_removes_short_cloud_spike():
    clear_mask = np.ones((100, 120), dtype=bool)
    # Simulate a cloud detector miss over the spike while retaining clouds elsewhere.
    clear_mask[75:95, 10:30] = False
    scene_inputs = {"clear_mask": clear_mask}
    left = np.column_stack(
        [
            np.linspace(10.0, 45.0, 20),
            np.full(20, 30.0),
        ]
    )
    spike = np.array(
        [
            [48.0, 30.0],
            [51.0, 23.0],
            [54.0, 16.0],
            [57.0, 23.0],
            [60.0, 30.0],
        ]
    )
    right = np.column_stack(
        [
            np.linspace(63.0, 105.0, 20),
            np.full(20, 30.0),
        ]
    )
    shoreline = np.vstack([left, spike, right]).astype(np.float32)
    reference = np.column_stack(
        [
            np.linspace(10.0, 105.0, 80),
            np.full(80, 30.0),
        ]
    ).astype(np.float32)

    corrected = _regularize_cloud_reference_detours(
        {"shorelines": [shoreline], "postprocess": {}},
        scene_inputs,
        {"method": "awei", "shorelines": [reference]},
    )

    metadata = corrected["postprocess"]["cloud_reference_detour_regularization"]
    assert metadata["corrected_detours"] == 1
    assert float(np.min(corrected["shorelines"][0][:, 1])) > 27.0


def test_regularize_cloud_reference_detours_removes_single_apex_cloud_spike():
    clear_mask = np.ones((100, 120), dtype=bool)
    clear_mask[72:94, 42:66] = False
    scene_inputs = {"clear_mask": clear_mask}
    left = np.column_stack(
        [
            np.linspace(10.0, 45.0, 20),
            np.full(20, 30.0),
        ]
    )
    apex = np.array([[54.0, 16.0]], dtype=np.float32)
    right = np.column_stack(
        [
            np.linspace(63.0, 105.0, 20),
            np.full(20, 30.0),
        ]
    )
    shoreline = np.vstack([left, apex, right]).astype(np.float32)
    reference = np.column_stack(
        [
            np.linspace(10.0, 105.0, 80),
            np.full(80, 30.0, dtype=np.float32),
        ]
    ).astype(np.float32)

    corrected = _regularize_cloud_reference_detours(
        {"shorelines": [shoreline], "postprocess": {}},
        scene_inputs,
        {"method": "awei", "shorelines": [reference]},
    )

    metadata = corrected["postprocess"]["cloud_reference_detour_regularization"]
    assert metadata["corrected_detours"] == 1
    assert float(np.min(corrected["shorelines"][0][:, 1])) > 27.0


def test_regularize_cloud_reference_detours_accepts_short_spike_when_reference_path_is_longer():
    clear_mask = np.ones((120, 140), dtype=bool)
    clear_mask[8:62, 18:100] = False
    scene_inputs = {"clear_mask": clear_mask}
    shoreline = np.array(
        [
            [20.0, 30.0],
            [35.0, 28.0],
            [50.0, 27.0],
            [65.0, 28.0],
            [80.0, 30.0],
        ],
        dtype=np.float32,
    )
    reference = np.array(
        [
            [20.0, 30.0],
            [30.0, 22.0],
            [40.0, 14.0],
            [50.0, 10.0],
            [60.0, 14.0],
            [70.0, 22.0],
            [80.0, 30.0],
        ],
        dtype=np.float32,
    )

    corrected = _regularize_cloud_reference_detours(
        {"shorelines": [shoreline], "postprocess": {}},
        scene_inputs,
        {"method": "awei", "shorelines": [reference]},
    )

    metadata = corrected["postprocess"]["cloud_reference_detour_regularization"]
    assert metadata["corrected_detours"] == 1
    assert metadata["corrected_short_spikes"] == 1
    assert float(np.min(corrected["shorelines"][0][:, 1])) < 18.0


def test_post_regularization_clear_anchor_ignores_vertices_too_close_to_cloud_edge():
    clear_mask = np.ones((100, 140), dtype=bool)
    clear_mask[40:65, 45:75] = False
    scene_inputs = {"clear_mask": clear_mask}
    smooth = np.column_stack(
        [
            np.linspace(20.0, 100.0, 17),
            np.full(17, 30.0),
        ]
    ).astype(np.float32)
    anchor = np.array(
        [
            [20.0, 30.0],
            [35.0, 30.0],
            [50.0, 30.0],
            [55.0, 25.0],
            [60.0, 25.0],
            [65.0, 25.0],
            [70.0, 30.0],
            [85.0, 30.0],
            [100.0, 30.0],
        ],
        dtype=np.float32,
    )
    result = {
        "shorelines": [smooth],
        "observed_clear_anchor_shorelines": [anchor],
        "postprocess": {},
    }

    low_buffer = _apply_clear_observation_anchor_to_result(
        result,
        scene_inputs,
        {
            "enabled": True,
            "clear_anchor_enabled": True,
            "clear_anchor_max_distance_px": 6.0,
            "clear_anchor_strength": 1.0,
            "clear_anchor_cloud_buffer_px": 5,
        },
        metadata_key="test_anchor_low_buffer",
    )
    high_buffer = _apply_clear_observation_anchor_to_result(
        result,
        scene_inputs,
        {
            "enabled": True,
            "clear_anchor_enabled": True,
            "clear_anchor_max_distance_px": 6.0,
            "clear_anchor_strength": 1.0,
            "clear_anchor_cloud_buffer_px": 12,
        },
        metadata_key="test_anchor_high_buffer",
    )

    assert float(np.min(low_buffer["shorelines"][0][:, 1])) < 27.0
    assert float(np.min(high_buffer["shorelines"][0][:, 1])) > 29.0


def test_regularize_cloud_reference_detours_completes_short_boundary_tail():
    clear_mask = np.ones((100, 120), dtype=bool)
    clear_mask[65:, 85:] = False
    scene_inputs = {"clear_mask": clear_mask}
    shoreline = np.column_stack(
        [
            np.linspace(90.0, 100.0, 30),
            np.linspace(55.0, 88.0, 30),
        ]
    ).astype(np.float32)
    reference = np.column_stack(
        [
            np.linspace(90.0, 103.0, 50),
            np.linspace(55.0, 99.0, 50),
        ]
    ).astype(np.float32)

    corrected = _regularize_cloud_reference_detours(
        {"shorelines": [shoreline], "postprocess": {}},
        scene_inputs,
        {"method": "awei", "shorelines": [reference]},
    )

    metadata = corrected["postprocess"]["cloud_reference_detour_regularization"]
    assert metadata["completed_reference_tails"] == 1
    assert float(np.max(corrected["shorelines"][0][:, 1])) == 99.0


def test_regularize_cloud_backfilled_shorelines_flattens_short_cloud_spike():
    clear_mask = np.ones((100, 120), dtype=bool)
    clear_mask[12:40, 44:64] = False
    scene_inputs = {"clear_mask": clear_mask}
    left = np.column_stack(
        [
            np.linspace(10.0, 45.0, 20),
            np.full(20, 30.0),
        ]
    )
    spike = np.array(
        [
            [48.0, 30.0],
            [51.0, 23.0],
            [54.0, 16.0],
            [57.0, 23.0],
            [60.0, 30.0],
        ],
        dtype=np.float32,
    )
    right = np.column_stack(
        [
            np.linspace(63.0, 105.0, 20),
            np.full(20, 30.0),
        ]
    )
    shoreline = np.vstack([left, spike, right]).astype(np.float32)

    corrected = _regularize_cloud_backfilled_shorelines(
        {"shorelines": [shoreline], "postprocess": {}},
        scene_inputs,
        cloud_buffer_px=6,
        min_run_points=5,
        max_interpolation_run_points=160,
        simplify_tolerance_px=0.9,
        smoothing_sigma=1.8,
    )

    metadata = corrected["postprocess"]["cloud_morphology_cleanup"]
    assert metadata["applied"] is True
    assert metadata["cleaned_runs"] == 1
    assert float(np.min(corrected["shorelines"][0][:, 1])) > 24.0


def test_reference_shape_guard_rejects_candidate_that_drifts_from_phase2_shape():
    clear_mask = np.ones((80, 120), dtype=bool)
    clear_mask[10:45, 30:80] = False
    scene_inputs = {"clear_mask": clear_mask}
    reference = {
        "shorelines": [
            np.array([[20.0, 30.0], [50.0, 30.0], [80.0, 30.0]], dtype=np.float32)
        ]
    }
    original = {
        "shorelines": [
            np.array([[20.0, 30.0], [50.0, 31.0], [80.0, 30.0]], dtype=np.float32)
        ],
        "postprocess": {},
    }
    drifted = {
        "shorelines": [
            np.array([[20.0, 30.0], [50.0, 20.0], [80.0, 30.0]], dtype=np.float32)
        ],
        "postprocess": {"cloud_morphology_cleanup": {"applied": True}},
    }

    selected = _accept_candidate_by_reference_shape(
        original,
        drifted,
        scene_inputs,
        reference,
        cloud_buffer_px=6,
        max_mae_increase_px=0.35,
    )

    metadata = selected["postprocess"]["reference_shape_guard"]
    assert metadata["accepted"] is False
    assert np.array_equal(selected["shorelines"][0], original["shorelines"][0])


def test_extend_shoreline_endpoint_to_bottom_image_boundary():
    shoreline = np.column_stack(
        [
            np.linspace(70.0, 82.0, 40),
            np.linspace(35.0, 88.0, 40),
        ]
    ).astype(np.float32)

    completed = _extend_shoreline_endpoints_to_image_boundary(
        {"shorelines": [shoreline], "postprocess": {}},
        (100, 120),
        max_extension_px=30.0,
    )

    metadata = completed["postprocess"]["image_boundary_completion"]
    output = completed["shorelines"][0]
    assert metadata["applied"] is True
    assert metadata["completed_endpoints"] == 1
    assert np.isclose(output[-1, 1], 99.0)
    assert output[-1, 0] > shoreline[-1, 0]


def test_boundary_completion_does_not_extend_distant_endpoint():
    shoreline = np.column_stack(
        [
            np.linspace(40.0, 50.0, 30),
            np.linspace(30.0, 50.0, 30),
        ]
    ).astype(np.float32)

    completed = _extend_shoreline_endpoints_to_image_boundary(
        {"shorelines": [shoreline], "postprocess": {}},
        (100, 120),
        max_extension_px=30.0,
    )

    metadata = completed["postprocess"]["image_boundary_completion"]
    assert metadata["applied"] is False
    assert np.array_equal(completed["shorelines"][0], shoreline)


def test_clean_postprocessing_stale_outputs_removes_reference_outputs(tmp_path):
    (tmp_path / "geojson").mkdir()
    (tmp_path / "png").mkdir()
    (tmp_path / "json").mkdir()
    (tmp_path / "jpg").mkdir()

    legacy_geojson = tmp_path / "geojson" / "postprocessed_shoreline.geojson"
    reference_png = tmp_path / "png" / "reference_awei_shoreline_map.png"
    reference_json = tmp_path / "json" / "reference_awei_metadata.json"
    selection_json = tmp_path / "json" / "postprocessing_selection.json"
    keep_png = tmp_path / "png" / "postprocessed_shoreline_map.png"

    legacy_geojson.write_text("stale", encoding="utf-8")
    reference_png.write_text("stale", encoding="utf-8")
    reference_json.write_text("stale", encoding="utf-8")
    selection_json.write_text("stale", encoding="utf-8")
    keep_png.write_text("keep", encoding="utf-8")

    removed = run_water_detection.clean_postprocessing_stale_outputs(tmp_path)
    removed_names = {path.name for path in removed}

    assert "postprocessed_shoreline.geojson" in removed_names
    assert "postprocessed_shoreline_map.png" in removed_names
    assert "reference_awei_shoreline_map.png" in removed_names
    assert "reference_awei_metadata.json" in removed_names
    assert "postprocessing_selection.json" in removed_names
    assert not (tmp_path / "geojson").exists()
    assert not keep_png.exists()


def test_format_overview_panel_title_wraps_long_titles():
    title = (
        "Reconstructed AWEI Water-Index Workflow (conf=0.63) "
        "HIGH-UNCERTAINTY FALLBACK-TO-BASELINE + Datum-corrected shoreline"
    )

    formatted = _format_overview_panel_title("(d)", title, max_line_length=34, max_lines=3)

    assert formatted.startswith("(d) ")
    assert "\n" in formatted
    assert max(len(line) for line in formatted.splitlines()) <= 38
