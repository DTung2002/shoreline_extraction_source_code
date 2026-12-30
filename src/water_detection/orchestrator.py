from pathlib import Path
from datetime import datetime, timezone
import json

import numpy as np
from pyproj import Transformer
from scipy.ndimage import distance_transform_edt, uniform_filter
from skimage import morphology
from shapely.geometry import LineString, Point
from shapely.ops import substring

from src.analysis.visualize import (
    plot_tidal_correction_metrics,
    plot_tidal_correction_overlay,
    plot_water_detection_overview,
)
from src.config.config import (
    DEFAULT_SHORELINE_REFINEMENT_CONFIG,
    DEFAULT_TEMPORAL_REFERENCE_CONFIG,
    DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG,
    DEFAULT_UPSAMPLE,
)
from src.reconstruction.cloud_mask import detect_shoreline_gap_regions
from src.io.interactive_map import export_simple_viewer
from src.postprocess.smooth import refine_shorelines, simplify_segment_coords, smooth_segment_coords
from src.postprocess.tidal_datum_correction import (
    apply_tidal_datum_correction,
    apply_tidal_level_normalization,
)
from src.reconstruction.dem_integration import estimate_profile_pixel_size, fetch_copernicus_dem_for_profile
from src.reconstruction.tide import validate_tide_data
from src.reconstruction.workflow import reconstruct_and_extract_shoreline
from src.io.save_vector import save_shoreline
from src.water_detection.workflows import (
    run_awei_water_detection,
)


def _to_jsonable(value):
    if isinstance(value, np.ndarray):
        if value.size > 2048 or value.dtype == np.bool_:
            summary = {
                "type": "ndarray_summary",
                "dtype": str(value.dtype),
                "shape": list(value.shape),
                "size": int(value.size),
            }
            if value.dtype == np.bool_:
                summary["true_count"] = int(np.count_nonzero(value))
            return summary
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    return value


def _summarize_ndarray(array):
    arr = np.asarray(array)
    summary = {
        "type": "ndarray_summary",
        "dtype": str(arr.dtype),
        "shape": list(arr.shape),
        "size": int(arr.size),
    }
    if arr.size == 0:
        return summary
    if arr.dtype == np.bool_:
        summary["true_count"] = int(np.count_nonzero(arr))
        return summary
    if np.issubdtype(arr.dtype, np.number):
        finite_mask = np.isfinite(arr)
        summary["finite_count"] = int(np.count_nonzero(finite_mask))
        if np.any(finite_mask):
            finite_values = arr[finite_mask]
            summary["min"] = float(np.min(finite_values))
            summary["max"] = float(np.max(finite_values))
        return summary
    return summary


def _to_compact_jsonable(value, *, array_threshold=1024):
    if isinstance(value, np.ndarray):
        if value.ndim >= 2 or value.size > array_threshold:
            return _summarize_ndarray(value)
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _to_compact_jsonable(item, array_threshold=array_threshold) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_compact_jsonable(item, array_threshold=array_threshold) for item in value]
    return value


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def _scene_output_root(output_root, scene_id=None):
    root = Path(output_root)
    if scene_id:
        root = root / "scenes" / scene_id
    return root


def _method_output_paths(output_root, method_name, scene_id=None, file_stem=None):
    scene_root = _scene_output_root(output_root, scene_id=scene_id)
    stem = file_stem or method_name
    vector_stem = {
        "target_awei": "target_awei_observed_shoreline",
        "postprocessed": "postprocessed_shoreline",
    }.get(stem, f"{stem}_shoreline")
    return {
        "overview": scene_root / "png" / f"{stem}_overview.png",
        "map_png": scene_root / "png" / f"{stem}_shoreline_map.png",
        "map_jpg": scene_root / "jpg" / f"{stem}_shoreline_map.jpg",
        "tidal_correction_overlay": scene_root / "png" / f"{stem}_tidal_correction_before_after.png",
        "tidal_correction_metrics": scene_root / "png" / f"{stem}_tidal_correction_metrics.png",
        "metadata": scene_root / "json" / f"{stem}_metadata.json",
        "vector_geojson": scene_root / "geojson" / f"{vector_stem}.geojson",
        "provenance_geojson": scene_root / "geojson" / f"{vector_stem}_provenance.geojson",
    }


def infer_scene_id(safe_path):
    safe_path = Path(safe_path)
    if safe_path.name.upper().endswith(".SAFE"):
        return safe_path.name[:-5]
    return safe_path.stem


def infer_scene_timestamp(safe_path):
    """
    Infer acquisition timestamp from Sentinel-2 SAFE naming convention.
    """
    scene_id = infer_scene_id(safe_path)
    parts = scene_id.split("_")
    for token in parts:
        if len(token) == 15 and token.endswith("Z") is False and "T" in token:
            try:
                return datetime.strptime(token, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    raise ValueError(f"Could not infer acquisition timestamp from scene id: {scene_id}")


def infer_scene_location(profile):
    """
    Infer scene center as (lat, lon) from raster profile.
    """
    transform = profile["transform"]
    height = int(profile["height"])
    width = int(profile["width"])
    crs = profile["crs"]

    center_col = width / 2.0
    center_row = height / 2.0
    center_x, center_y = transform * (center_col, center_row)

    transformer = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    lon, lat = transformer.transform(center_x, center_y)
    return float(lat), float(lon)


def _apply_tidal_datum_correction_to_result(
    result,
    scene_inputs,
    tide_info,
    datum_correction_config,
):
    config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    if not config.get("enabled", False):
        return result

    updated = dict(result)
    tide_metadata = {
        "applied": False,
        "reason": None,
        "tide_level_m": float(tide_info.get("tide_level", 0.0)),
        "target_datum_m": float(config.get("target_datum_m", 0.0)),
        "tide_method": config.get("tide_method", "pyTMD"),
        "tide_valid": bool(tide_info.get("valid", False)),
        "warning": tide_info.get("warning"),
        "tide_source": tide_info.get("source"),
        "tide_source_quality": tide_info.get("source_quality"),
        "tide_reference_datum": tide_info.get("reference_datum"),
        "tide_fallback_used": bool(tide_info.get("fallback_used", False)),
        "tide_source_detail": tide_info.get("source_detail"),
        "tide_model_grid_latitude": tide_info.get("model_grid_latitude"),
        "tide_model_grid_longitude": tide_info.get("model_grid_longitude"),
        "wave_height_m": tide_info.get("wave_height_m"),
        "wave_period_s": tide_info.get("wave_period_s"),
        "wave_direction_deg": tide_info.get("wave_direction_deg"),
        "wind_wave_height_m": tide_info.get("wind_wave_height_m"),
        "swell_wave_height_m": tide_info.get("swell_wave_height_m"),
        "ocean_current_velocity_kmh": tide_info.get("ocean_current_velocity_kmh"),
        "sea_state_quality": tide_info.get("sea_state_quality"),
        "sea_state_warning": tide_info.get("sea_state_warning"),
    }

    if not tide_info.get("valid", False):
        tide_metadata["reason"] = tide_info.get("warning") or "Tide prediction is not valid."
    else:
        updated["tidal_datum_uncorrected_shorelines"] = [
            np.asarray(line, dtype=np.float32).copy()
            for line in updated.get("shorelines", [])
        ]
        correction = apply_tidal_datum_correction(
            updated.get("shorelines", []),
            dem_data=scene_inputs.get("dem_data"),
            profile=scene_inputs.get("profile"),
            tide_level=tide_info["tide_level"],
            target_datum_m=config.get("target_datum_m", 0.0),
            min_slope_percent=config.get("min_slope_percent", 1.0),
            max_shift_m=config.get("max_shift_m", 250.0),
            max_reference_elevation_m=config.get("max_reference_elevation_m", 20.0),
            shift_smoothing_sigma_vertices=config.get("shift_smoothing_sigma_vertices", 3.0),
            robust_slope_window_px=config.get("robust_slope_window_px", 0),
            robust_slope_percentile=config.get("robust_slope_percentile", 50.0),
            slope_source=config.get("slope_source", "fixed"),
            beach_slope_percent=config.get("beach_slope_percent", 2.25),
            beach_slope_reference_range_percent=config.get(
                "beach_slope_reference_range_percent", [1.5, 3.0]
            ),
        )
        updated["shorelines"] = correction["shorelines"]
        tide_metadata.update(correction["metadata"])

    postprocess = dict(updated.get("postprocess") or {})
    postprocess["tidal_datum_correction"] = tide_metadata
    updated["postprocess"] = postprocess

    if tide_metadata.get("applied", False):
        updated["title"] = f"{updated['title']} + Datum-corrected shoreline"
    return updated


def _normalize_reference_result_to_target_tide(
    reference_result,
    scene_inputs,
    reference_metadata,
    datum_correction_config=None,
):
    config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    metadata = {
        "enabled": bool(config.get("reference_tide_normalization_enabled", True)),
        "applied": False,
        "reason": None,
        "target_tide_level_m": reference_metadata.get("target_tide_level_m"),
        "reference_tide_level_m": reference_metadata.get("tide_level_m"),
        "target_tide_valid": reference_metadata.get("target_tide_valid"),
        "reference_tide_valid": reference_metadata.get("tide_valid"),
        "tide_method": reference_metadata.get("tide_method") or reference_metadata.get("target_tide_method"),
        "target_tide_source": reference_metadata.get("target_tide_source"),
        "reference_tide_source": reference_metadata.get("tide_source"),
        "target_tide_source_quality": reference_metadata.get("target_tide_source_quality"),
        "reference_tide_source_quality": reference_metadata.get("tide_source_quality"),
        "target_tide_reference_datum": reference_metadata.get("target_tide_reference_datum"),
        "reference_tide_reference_datum": reference_metadata.get("tide_reference_datum"),
        "target_wave_height_m": reference_metadata.get("target_wave_height_m"),
        "reference_wave_height_m": reference_metadata.get("wave_height_m"),
        "target_sea_state_quality": reference_metadata.get("target_sea_state_quality"),
        "reference_sea_state_quality": reference_metadata.get("sea_state_quality"),
        "geometry_compatible": True,
    }
    updated_reference = dict(reference_result or {})
    if reference_result is None:
        metadata["enabled"] = False
        metadata["geometry_compatible"] = False
        metadata["reason"] = "No temporal reference shoreline result was supplied."
        return reference_result, metadata
    if not metadata["enabled"]:
        metadata["reason"] = "Reference-to-target tide normalization is disabled."
        return updated_reference, metadata

    target_tide = reference_metadata.get("target_tide_level_m")
    reference_tide = reference_metadata.get("tide_level_m")
    if target_tide is None or reference_tide is None:
        metadata["reason"] = "Target/reference tide metadata is incomplete."
        return updated_reference, metadata

    if not bool(reference_metadata.get("target_tide_valid", True)) or not bool(reference_metadata.get("tide_valid", True)):
        metadata["geometry_compatible"] = False
        metadata["reason"] = "Target/reference tide prediction is invalid."
        return updated_reference, metadata

    correction = apply_tidal_level_normalization(
        updated_reference.get("shorelines", []),
        dem_data=scene_inputs.get("dem_data"),
        profile=scene_inputs.get("profile"),
        source_level_m=reference_tide,
        target_level_m=target_tide,
        normalization_stage="reference_to_target_tide",
        normalization_target_label="target scene water level",
        min_slope_percent=config.get("min_slope_percent", 1.0),
        max_shift_m=config.get("max_shift_m", 250.0),
        max_reference_elevation_m=config.get("max_reference_elevation_m", 20.0),
        shift_smoothing_sigma_vertices=config.get("shift_smoothing_sigma_vertices", 3.0),
        robust_slope_window_px=config.get("robust_slope_window_px", 0),
        robust_slope_percentile=config.get("robust_slope_percentile", 50.0),
        slope_source=config.get("slope_source", "fixed"),
        beach_slope_percent=config.get("beach_slope_percent", 2.25),
        beach_slope_reference_range_percent=config.get(
            "beach_slope_reference_range_percent", [1.5, 3.0]
        ),
    )
    metadata.update(correction["metadata"])
    updated_reference["shorelines"] = correction["shorelines"]
    postprocess = dict(updated_reference.get("postprocess") or {})
    postprocess["reference_tide_normalization"] = metadata
    updated_reference["postprocess"] = postprocess
    if metadata.get("applied", False):
        updated_reference["title"] = f"{updated_reference.get('title', updated_reference.get('method', 'reference'))} + Tide-normalized reference"
    return updated_reference, metadata


def _apply_shoreline_refinement_to_result(
    result,
    scene_inputs,
    shoreline_refinement_config,
):
    config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    if not config.get("enabled", False):
        return result

    updated = dict(result)
    cloud_mask = ~np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    reconstruction_zone_mask = np.asarray(
        updated.get("reconstruction_zone_mask", np.zeros_like(cloud_mask, dtype=bool)),
        dtype=bool,
    )
    cloud_bridge_mask = cloud_mask | reconstruction_zone_mask
    refinement_join_gap_m = float(config.get("max_join_gap_m", 180.0))
    refinement_join_angle_deg = float(config.get("max_join_angle_deg", 75.0))
    min_cloud_bridge_ratio = float(config.get("min_cloud_bridge_ratio", 0.25))

    if updated.get("reconstruction_applied") and config.get("adaptive_join_enabled", True):
        gap_info = updated.get("reconstruction_gap_info") or {}
        gap_sizes = np.asarray(gap_info.get("gap_sizes", []), dtype=float)
        if gap_sizes.size > 0:
            adaptive_join_gap_m = float(
                np.percentile(gap_sizes, float(config.get("adaptive_join_percentile", 90.0))) * 10.0
            )
            adaptive_join_gap_m *= float(config.get("adaptive_join_scale", 1.1))
            refinement_join_gap_m = min(
                max(refinement_join_gap_m, adaptive_join_gap_m),
                float(config.get("max_adaptive_join_gap_m", 1200.0)),
            )
        refinement_join_angle_deg = max(
            refinement_join_angle_deg,
            float(config.get("reconstructed_max_join_angle_deg", 105.0)),
        )
        min_cloud_bridge_ratio = min(
            min_cloud_bridge_ratio,
            float(config.get("reconstructed_min_cloud_bridge_ratio", 0.05)),
        )

    refinement = refine_shorelines(
        updated.get("shorelines", []),
        profile=scene_inputs.get("profile"),
        cloud_mask=cloud_bridge_mask,
        simplify_tolerance_px=config.get("simplify_tolerance_px", 1.5),
        smoothing_sigma=config.get("smoothing_sigma", 1.25),
        min_points=config.get("min_points", 16),
        min_output_points=config.get("min_output_points", 8),
        max_join_gap_m=refinement_join_gap_m,
        max_join_angle_deg=refinement_join_angle_deg,
        min_cloud_bridge_ratio=min_cloud_bridge_ratio,
        bridge_step_px=config.get("bridge_step_px", 1.0),
    )
    refined_shorelines = refinement["shorelines"]
    anchor = _anchor_clear_supported_vertices(
        refined_shorelines,
        scene_inputs,
        result.get("observed_clear_anchor_shorelines"),
        enabled=config.get("clear_anchor_enabled", True),
        max_distance_px=config.get("clear_anchor_max_distance_px", 6.0),
        strength=config.get("clear_anchor_strength", 0.85),
        cloud_buffer_px=config.get("clear_anchor_cloud_buffer_px", 5),
    )
    updated["shorelines"] = anchor["shorelines"]

    postprocess = dict(updated.get("postprocess") or {})
    postprocess["shoreline_refinement"] = refinement["metadata"]
    postprocess["clear_observation_anchor"] = anchor["metadata"]
    postprocess["final_output_segments"] = len(anchor["shorelines"])
    updated["postprocess"] = postprocess
    return updated


def _apply_land_boundary_guard(result, scene_inputs, shoreline_refinement_config=None):
    """Keep final shoreline vertices on the water side of supported land.

    Temporal guidance and tidal displacement operate on vectors after the
    spectral contour has been extracted. A small inland shift can therefore
    survive even when the original AWEI contour was valid. This guard uses
    scene land support as a generic geometric constraint and snaps only
    vertices that fall inside land near its boundary.
    """
    config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    updated = dict(result)
    postprocess = dict(updated.get("postprocess") or {})
    shorelines = [
        _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        for segment in (result.get("shorelines") or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    metadata = {
        "enabled": bool(config.get("land_boundary_guard_enabled", True)),
        "applied": False,
        "input_vertices": int(sum(len(segment) for segment in shorelines)),
        "snapped_vertices": 0,
        "max_snap_distance_px": float(config.get("land_boundary_max_snap_distance_px", 20.0)),
        "reason": None,
    }
    if not metadata["enabled"]:
        metadata["reason"] = "Land-boundary guard disabled."
        postprocess["land_boundary_guard"] = metadata
        updated["postprocess"] = postprocess
        return updated

    land_mask = scene_inputs.get("land_mask")
    if land_mask is None:
        metadata["reason"] = "No scene land support was supplied."
        postprocess["land_boundary_guard"] = metadata
        updated["postprocess"] = postprocess
        return updated

    land_mask = np.asarray(land_mask, dtype=bool)
    if land_mask.ndim != 2 or not np.any(land_mask):
        metadata["reason"] = "Scene land support is empty."
        postprocess["land_boundary_guard"] = metadata
        updated["postprocess"] = postprocess
        return updated
    if np.all(land_mask):
        metadata["reason"] = "Scene land support has no non-land boundary pixels."
        postprocess["land_boundary_guard"] = metadata
        updated["postprocess"] = postprocess
        return updated

    land_distance, nearest_non_land = distance_transform_edt(
        land_mask,
        return_indices=True,
    )
    max_snap_distance = max(float(metadata["max_snap_distance_px"]), 0.0)
    corrected = []
    for segment in shorelines:
        updated_segment = segment.copy()
        rows = np.clip(np.rint(segment[:, 1]).astype(int), 0, land_mask.shape[0] - 1)
        cols = np.clip(np.rint(segment[:, 0]).astype(int), 0, land_mask.shape[1] - 1)
        inside_land = land_mask[rows, cols]
        snap = inside_land & (land_distance[rows, cols] <= max_snap_distance)
        if np.any(snap):
            snap_rows = nearest_non_land[0, rows[snap], cols[snap]]
            snap_cols = nearest_non_land[1, rows[snap], cols[snap]]
            updated_segment[snap, 0] = snap_cols.astype(np.float32)
            updated_segment[snap, 1] = snap_rows.astype(np.float32)
            metadata["snapped_vertices"] += int(np.count_nonzero(snap))
        corrected.append(_deduplicate_segment_coords(updated_segment))

    metadata["applied"] = metadata["snapped_vertices"] > 0
    if not metadata["applied"]:
        metadata["reason"] = "No shoreline vertices fell inside supported land within the correction distance."
    postprocess["land_boundary_guard"] = metadata
    postprocess["final_output_segments"] = len(corrected)
    updated["shorelines"] = corrected
    updated["postprocess"] = postprocess
    return updated


def _anchor_clear_supported_vertices(
    shorelines,
    scene_inputs,
    anchor_shorelines=None,
    *,
    enabled=True,
    max_distance_px=6.0,
    strength=0.85,
    cloud_buffer_px=5,
):
    metadata = {
        "applied": False,
        "reason": None,
        "enabled": bool(enabled),
        "anchored_vertices": 0,
        "anchor_vertices": 0,
        "max_distance_px": float(max_distance_px),
        "strength": float(strength),
        "cloud_buffer_px": int(cloud_buffer_px),
    }
    output = [
        _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        for segment in (shorelines or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    if not enabled:
        metadata["reason"] = "Clear-observation anchoring disabled."
        return {"shorelines": output, "metadata": metadata}

    if anchor_shorelines is None:
        metadata["reason"] = "No observed clear anchor shoreline was attached to this result."
        return {"shorelines": output, "metadata": metadata}

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        metadata["reason"] = "Clear mask is unavailable."
        return {"shorelines": output, "metadata": metadata}

    stable_clear = clear_mask & (~_dilate_mask(~clear_mask, int(cloud_buffer_px)))
    anchor_points = []
    for segment in anchor_shorelines or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, stable_clear.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, stable_clear.shape[1] - 1)
        keep = stable_clear[rows, cols]
        if np.any(keep):
            anchor_points.append(coords[keep])
    if not anchor_points:
        metadata["reason"] = "No anchor vertices fell inside stable clear pixels."
        return {"shorelines": output, "metadata": metadata}

    from scipy.spatial import cKDTree

    anchor_points = np.vstack(anchor_points).astype(np.float32)
    metadata["anchor_vertices"] = int(anchor_points.shape[0])
    tree = cKDTree(anchor_points)
    anchored = []
    anchored_vertices = 0
    max_distance_px = float(max_distance_px)
    strength = float(np.clip(strength, 0.0, 1.0))
    for segment in output:
        updated = segment.copy()
        rows = np.clip(np.rint(updated[:, 1]).astype(int), 0, stable_clear.shape[0] - 1)
        cols = np.clip(np.rint(updated[:, 0]).astype(int), 0, stable_clear.shape[1] - 1)
        clear_vertices = stable_clear[rows, cols]
        if np.any(clear_vertices):
            distances, indices = tree.query(updated[clear_vertices], k=1)
            close = distances <= max_distance_px
            if np.any(close):
                clear_indices = np.flatnonzero(clear_vertices)
                snap_indices = clear_indices[close]
                targets = anchor_points[indices[close]]
                updated[snap_indices] = (
                    (1.0 - strength) * updated[snap_indices]
                    + strength * targets
                )
                anchored_vertices += int(np.count_nonzero(close))
        anchored.append(_deduplicate_segment_coords(updated.astype(np.float32)))

    metadata["anchored_vertices"] = int(anchored_vertices)
    metadata["applied"] = anchored_vertices > 0
    if not metadata["applied"]:
        metadata["reason"] = "No refined clear vertices were close enough to observed anchors."
    return {"shorelines": anchored, "metadata": metadata}


def _apply_clear_observation_anchor_to_result(
    result,
    scene_inputs,
    shoreline_refinement_config=None,
    *,
    metadata_key="post_regularization_clear_observation_anchor",
):
    config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    anchor = _anchor_clear_supported_vertices(
        result.get("shorelines", []),
        scene_inputs,
        result.get("observed_clear_anchor_shorelines"),
        enabled=config.get("clear_anchor_enabled", True),
        max_distance_px=config.get("clear_anchor_max_distance_px", 6.0),
        strength=config.get("clear_anchor_strength", 0.85),
        cloud_buffer_px=config.get("clear_anchor_cloud_buffer_px", 5),
    )
    updated = dict(result)
    updated["shorelines"] = anchor["shorelines"]
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = anchor["metadata"]
    postprocess["final_output_segments"] = len(anchor["shorelines"])
    updated["postprocess"] = postprocess
    return updated


def _clear_anchor_mae_px(result, scene_inputs, *, cloud_buffer_px=5):
    anchor_shorelines = result.get("observed_clear_anchor_shorelines")
    if not anchor_shorelines:
        return np.nan
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return np.nan
    stable_clear = clear_mask & (~_dilate_mask(~clear_mask, int(cloud_buffer_px)))
    anchor_mask = _rasterize_shoreline_vertices(anchor_shorelines, stable_clear.shape) & stable_clear
    if not np.any(anchor_mask):
        return np.nan
    result_mask = _rasterize_shoreline_vertices(result.get("shorelines", []), stable_clear.shape)
    if not np.any(result_mask):
        return np.inf
    distance_to_result = distance_transform_edt(~result_mask)
    return float(np.mean(distance_to_result[anchor_mask]))


def _reference_alignment_mae_px(result, reference_result, *, mask=None):
    if reference_result is None:
        return np.nan
    reference_shorelines = reference_result.get("shorelines") or []
    result_shorelines = result.get("shorelines") or []
    if not reference_shorelines or not result_shorelines:
        return np.nan

    shape = None
    if mask is not None:
        mask = np.asarray(mask, dtype=bool)
        if mask.size == 0:
            return np.nan
        shape = mask.shape

    if shape is None:
        all_segments = list(reference_shorelines) + list(result_shorelines)
        max_x = 0
        max_y = 0
        for segment in all_segments:
            coords = np.asarray(segment, dtype=np.float32)
            if coords.ndim != 2 or coords.shape[0] < 2:
                continue
            max_x = max(max_x, int(np.ceil(np.max(coords[:, 0]))))
            max_y = max(max_y, int(np.ceil(np.max(coords[:, 1]))))
        shape = (max_y + 2, max_x + 2)

    reference_mask = _rasterize_shoreline_vertices(reference_shorelines, shape)
    result_mask = _rasterize_shoreline_vertices(result_shorelines, shape)
    if mask is not None:
        reference_mask &= mask
        result_mask &= mask
    if not np.any(reference_mask) or not np.any(result_mask):
        return np.nan

    distance_to_reference = distance_transform_edt(~reference_mask)
    return float(np.mean(distance_to_reference[result_mask]))


def _topology_artifact_score(result, scene_inputs, temporal_reference_result=None):
    loop_count = _count_cloud_loop_artifacts(result, scene_inputs)
    detour_count = _count_cloud_reference_detour_artifacts(
        result,
        scene_inputs,
        temporal_reference_result,
    )
    return {
        "loop_candidates": int(loop_count),
        "detour_candidates": int(detour_count),
        "total": int(loop_count + detour_count),
    }


def _count_cloud_loop_artifacts(
    result,
    scene_inputs,
    *,
    cloud_buffer_px=12,
    max_chord_px=12.0,
    min_path_length_px=1000.0,
    min_path_to_chord_ratio=30.0,
    min_lateral_excursion_px=30.0,
    max_loop_points=120,
    min_cloud_ratio=0.15,
):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return 0
    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    count = 0
    for segment in result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 14:
            continue
        step_lengths = np.linalg.norm(np.diff(coords, axis=0), axis=1)
        cumulative = np.r_[0.0, np.cumsum(step_lengths)]
        candidates = []
        for start in range(0, coords.shape[0] - 12):
            stop_limit = min(coords.shape[0] - 1, start + int(max_loop_points))
            for stop in range(start + 12, stop_limit + 1):
                chord = float(np.linalg.norm(coords[stop] - coords[start]))
                if chord < 1e-6 or chord > float(max_chord_px):
                    continue
                path_length = float(cumulative[stop] - cumulative[start])
                if path_length < float(min_path_length_px):
                    continue
                path_to_chord_ratio = path_length / chord
                if path_to_chord_ratio < float(min_path_to_chord_ratio):
                    continue
                vector = coords[stop] - coords[start]
                vector_norm = float(np.linalg.norm(vector))
                if vector_norm < 1e-6:
                    continue
                subpath = coords[start : stop + 1]
                relative = subpath - coords[start]
                lateral = np.abs(vector[0] * relative[:, 1] - vector[1] * relative[:, 0]) / vector_norm
                if float(np.max(lateral)) < float(min_lateral_excursion_px):
                    continue
                if _sample_mask_ratio_along_coords(cloud_influence, subpath) < float(min_cloud_ratio):
                    continue
                candidates.append({"start": int(start), "stop": int(stop), "path_length": path_length})
        selected = []
        for candidate in sorted(candidates, key=lambda item: item["path_length"], reverse=True):
            if any(not (candidate["stop"] < chosen["start"] or candidate["start"] > chosen["stop"]) for chosen in selected):
                continue
            selected.append(candidate)
        count += len(selected)
    return int(count)


def _count_cloud_reference_detour_artifacts(
    result,
    scene_inputs,
    temporal_reference_result=None,
    *,
    cloud_buffer_px=25,
    min_run_points=24,
    max_endpoint_distance_px=40.0,
    min_path_length_ratio=2.00,
    min_mean_reference_distance_px=15.0,
    max_reference_path_length_px=900.0,
):
    if temporal_reference_result is None:
        return 0
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return 0
    reference_lines = []
    for segment in temporal_reference_result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim == 2 and coords.shape[0] >= 2:
            line = LineString(coords)
            if line.length > 0:
                reference_lines.append(line)
    if not reference_lines:
        return 0

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    count = 0
    for segment in result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        selected = []
        for start, end in _true_runs(cloud_influence[rows, cols]):
            current_path = coords[start:end]
            if current_path.shape[0] < int(min_run_points):
                continue
            current_line = LineString(current_path)
            current_length = float(current_line.length)
            if current_length <= 0:
                continue
            start_point = Point(coords[start])
            end_point = Point(coords[end - 1])
            found = False
            for line in reference_lines:
                start_distance = float(line.distance(start_point))
                end_distance = float(line.distance(end_point))
                if start_distance > float(max_endpoint_distance_px) or end_distance > float(max_endpoint_distance_px):
                    continue
                start_measure = line.project(start_point)
                end_measure = line.project(end_point)
                reference_length = abs(float(end_measure - start_measure))
                if reference_length <= 0 or reference_length > float(max_reference_path_length_px):
                    continue
                if current_length / max(reference_length, 1e-6) < float(min_path_length_ratio):
                    continue
                mean_reference_distance = float(np.mean([line.distance(Point(point)) for point in current_path]))
                if mean_reference_distance < float(min_mean_reference_distance_px):
                    continue
                found = True
                break
            if found and not any(not (end <= item[0] or start >= item[1]) for item in selected):
                selected.append((start, end))
        count += len(selected)
    return int(count)


def _regularize_cloud_artifacts_with_clear_guard(
    result,
    scene_inputs,
    temporal_reference_result,
    shoreline_refinement_config=None,
):
    config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    final_anchor_buffer_px = int(
        config.get(
            "final_regularization_clear_anchor_cloud_buffer_px",
            max(int(config.get("clear_anchor_cloud_buffer_px", 5)), 12),
        )
    )
    reference_cloud_buffer_px = int(config.get("final_regularization_reference_cloud_buffer_px", 8))
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    reference_influence_mask = None
    if clear_mask.size > 0:
        reference_influence_mask = _dilate_mask(~clear_mask, reference_cloud_buffer_px)
    before_mae_px = _clear_anchor_mae_px(
        result,
        scene_inputs,
        cloud_buffer_px=config.get("clear_anchor_cloud_buffer_px", 5),
    )
    before_topology = _topology_artifact_score(result, scene_inputs, temporal_reference_result)
    before_reference_mae_px = _reference_alignment_mae_px(
        result,
        temporal_reference_result,
        mask=reference_influence_mask,
    )
    loop_candidate = _regularize_cloud_near_closed_loops(result, scene_inputs)
    detour_candidate = _regularize_cloud_reference_detours(
        result,
        scene_inputs,
        temporal_reference_result,
    )
    both_candidate = _regularize_cloud_reference_detours(
        loop_candidate,
        scene_inputs,
        temporal_reference_result,
    )
    guard_enabled = bool(config.get("final_regularization_clear_guard_enabled", True))
    max_mae_px = float(config.get("final_regularization_max_clear_anchor_mae_px", 2.5))
    max_increase_px = float(config.get("final_regularization_max_clear_anchor_mae_increase_px", 0.75))
    reference_alignment_slack_px = float(
        config.get("final_regularization_reference_alignment_slack_px", 0.0)
    )
    min_reference_alignment_improvement_px = float(
        config.get("final_regularization_min_reference_alignment_improvement_px", 0.0)
    )

    accepted = []
    rejected = []
    for name, candidate in (
        ("loop_regularization", loop_candidate),
        ("detour_regularization", detour_candidate),
        ("loop_then_detour_regularization", both_candidate),
    ):
        final_anchor_config = {
            **config,
            "clear_anchor_cloud_buffer_px": final_anchor_buffer_px,
        }
        candidate = _apply_clear_observation_anchor_to_result(
            candidate,
            scene_inputs,
            shoreline_refinement_config=final_anchor_config,
            metadata_key=f"{name}_clear_observation_anchor",
        )
        after_mae_px = _clear_anchor_mae_px(
            candidate,
            scene_inputs,
            cloud_buffer_px=final_anchor_buffer_px,
        )
        after_topology = _topology_artifact_score(candidate, scene_inputs, temporal_reference_result)
        reference_mae_px = _reference_alignment_mae_px(
            candidate,
            temporal_reference_result,
            mask=reference_influence_mask,
        )
        candidate_postprocess = candidate.get("postprocess") or {}
        cleanup_count = int(
            (candidate_postprocess.get("cloud_loop_regularization") or {}).get("regularized_loops", 0)
        ) + int(
            (candidate_postprocess.get("cloud_reference_detour_regularization") or {}).get("corrected_detours", 0)
        )
        cleanup_applied = bool(
            (candidate_postprocess.get("cloud_loop_regularization") or {}).get("applied", False)
            or (candidate_postprocess.get("cloud_reference_detour_regularization") or {}).get("applied", False)
        )
        reason = None
        reference_improvement_px = (
            before_reference_mae_px - reference_mae_px
            if np.isfinite(before_reference_mae_px) and np.isfinite(reference_mae_px)
            else np.nan
        )
        allow_reference_slack = bool(
            np.isfinite(reference_improvement_px)
            and reference_improvement_px >= min_reference_alignment_improvement_px
        )
        if guard_enabled and np.isfinite(after_mae_px):
            if after_mae_px > max_mae_px:
                excess = after_mae_px - max_mae_px
                if not (allow_reference_slack and excess <= reference_alignment_slack_px):
                    reason = f"clear anchor MAE {after_mae_px:.2f}px exceeds limit {max_mae_px:.2f}px"
            elif np.isfinite(before_mae_px):
                mae_increase_px = after_mae_px - before_mae_px
                if mae_increase_px > max_increase_px:
                    excess = mae_increase_px - max_increase_px
                    if not (allow_reference_slack and excess <= reference_alignment_slack_px):
                        reason = (
                            f"clear anchor MAE increase {mae_increase_px:.2f}px "
                            f"exceeds limit {max_increase_px:.2f}px"
                        )
        if (not cleanup_applied) and after_topology["total"] >= before_topology["total"]:
            reason = reason or "topology artifact count did not improve"
        payload = {
            "name": name,
            "result": candidate,
            "clear_anchor_mae_px": after_mae_px,
            "reference_alignment_mae_px": reference_mae_px,
            "reference_alignment_improvement_px": reference_improvement_px,
            "topology": after_topology,
            "cleanup_count": cleanup_count,
            "cleanup_applied": cleanup_applied,
            "reason": reason,
        }
        if reason is None:
            accepted.append(payload)
        else:
            rejected.append(payload)

    if accepted:
        best = min(
            accepted,
            key=lambda item: (
                item["topology"]["total"],
                item["reference_alignment_mae_px"]
                if np.isfinite(item["reference_alignment_mae_px"])
                else np.inf,
                item["clear_anchor_mae_px"] if np.isfinite(item["clear_anchor_mae_px"]) else np.inf,
                -item["cleanup_count"],
            ),
        )
        selected = dict(best["result"])
        accepted_flag = True
        selected_name = best["name"]
        after_mae_px = best["clear_anchor_mae_px"]
        after_topology = best["topology"]
        reason = None
    else:
        selected = dict(result)
        accepted_flag = False
        selected_name = "original"
        after_mae_px = before_mae_px
        after_topology = before_topology
        reason = "no topology cleanup candidate passed the clear-anchor guard"

    postprocess = dict(selected.get("postprocess") or {})
    postprocess["final_regularization_clear_guard"] = {
        "enabled": guard_enabled,
        "accepted": accepted_flag,
        "selected_candidate": selected_name,
        "reason": reason,
        "before_clear_anchor_mae_px": before_mae_px,
        "after_clear_anchor_mae_px": after_mae_px,
        "before_topology": before_topology,
        "after_topology": after_topology,
        "before_reference_alignment_mae_px": before_reference_mae_px,
        "max_clear_anchor_mae_px": max_mae_px,
        "max_clear_anchor_mae_increase_px": max_increase_px,
        "final_clear_anchor_cloud_buffer_px": int(final_anchor_buffer_px),
        "reference_cloud_buffer_px": int(reference_cloud_buffer_px),
        "reference_alignment_slack_px": float(reference_alignment_slack_px),
        "min_reference_alignment_improvement_px": float(min_reference_alignment_improvement_px),
        "rejected_candidates": [
            {
                "name": item["name"],
                "reason": item["reason"],
                "clear_anchor_mae_px": item["clear_anchor_mae_px"],
                "reference_alignment_mae_px": item["reference_alignment_mae_px"],
                "reference_alignment_improvement_px": item["reference_alignment_improvement_px"],
                "topology": item["topology"],
                "cleanup_count": item["cleanup_count"],
                "cleanup_applied": item["cleanup_applied"],
            }
            for item in rejected
        ],
    }
    selected["postprocess"] = postprocess
    return selected


def _accept_candidate_by_reference_shape(
    original,
    candidate,
    scene_inputs,
    reference_result,
    *,
    cloud_buffer_px=8,
    max_mae_increase_px=0.35,
):
    if reference_result is None:
        return original
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return original
    cloud_influence_mask = _dilate_mask(~clear_mask, int(cloud_buffer_px))
    before_mae = _reference_alignment_mae_px(
        original,
        reference_result,
        mask=cloud_influence_mask,
    )
    after_mae = _reference_alignment_mae_px(
        candidate,
        reference_result,
        mask=cloud_influence_mask,
    )
    if np.isfinite(after_mae) and (
        not np.isfinite(before_mae) or after_mae <= before_mae + float(max_mae_increase_px)
    ):
        updated = dict(candidate)
        postprocess = dict(updated.get("postprocess") or {})
        postprocess["reference_shape_guard"] = {
            "accepted": True,
            "cloud_buffer_px": int(cloud_buffer_px),
            "before_reference_mae_px": before_mae,
            "after_reference_mae_px": after_mae,
            "max_reference_mae_increase_px": float(max_mae_increase_px),
        }
        updated["postprocess"] = postprocess
        return updated

    updated = dict(original)
    postprocess = dict(updated.get("postprocess") or {})
    postprocess["reference_shape_guard"] = {
        "accepted": False,
        "cloud_buffer_px": int(cloud_buffer_px),
        "before_reference_mae_px": before_mae,
        "after_reference_mae_px": after_mae,
        "max_reference_mae_increase_px": float(max_mae_increase_px),
        "reason": "candidate drifted too far from phase-2 reference shoreline",
    }
    updated["postprocess"] = postprocess
    return updated


def run_reconstructed_water_detection(
    scene_inputs,
    timestamp,
    location,
    dem_path=None,
    reconstruction_config=None,
    shoreline_config=None,
    fallback_result=None,
    source_field=None,
    method_name="awei_reconstructed",
    display_label="Reconstructed AWEI_sh Water Score Map",
    title_prefix="Reconstructed AWEI_sh Water-Index Workflow",
):
    """
    Run the single-temporal reconstruction pipeline as an additional shoreline method.
    """
    source_water_score = np.asarray(
        scene_inputs["water_score"] if source_field is None else source_field,
        dtype=np.float32,
    )
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size > 0 and np.all(clear_mask):
        fallback_shorelines = [] if fallback_result is None else list(fallback_result.get("shorelines", []))
        water_score_map = np.asarray(
            source_water_score if fallback_result is None else fallback_result.get("display_field", source_water_score),
            dtype=np.float32,
        )
        return {
            "method": method_name,
            "shorelines": fallback_shorelines,
            "display_field": water_score_map,
            "display_label": display_label,
            "display_range": (0.0, 1.0),
            "title": f"{title_prefix} (conf=1.00)",
            "reconstruction": {
                "confidence": 1.0,
                "components": {"gap": 1.0, "geometry": 1.0, "dem": 1.0, "tide": 1.0, "slope": 1.0},
                "flags": [],
                "weights_used": {},
                "high_uncertainty": False,
                "reasons": [],
            },
            "reconstruction_applied": False,
            "reconstruction_mode": "cloud_dem_tide",
            "reconstruction_report": "No cloud gaps detected along shoreline.",
        }

    reconstruction_inputs = dict(scene_inputs)
    reconstruction_inputs["water_score"] = source_water_score
    result = reconstruct_and_extract_shoreline(
        scene_inputs=reconstruction_inputs,
        timestamp=timestamp,
        location=location,
        dem_path=dem_path,
        config=reconstruction_config,
        shoreline_config=shoreline_config,
        base_shorelines=None if fallback_result is None else fallback_result.get("shorelines"),
    )

    water_score_map_used = np.asarray(result["water_score_map_used"], dtype=np.float32)
    confidence = result.get("reconstruction", {})
    overall_confidence = confidence.get("confidence", 0.0)
    uncertainty_suffix = " HIGH-UNCERTAINTY" if confidence.get("high_uncertainty", False) else ""
    fallback_suffix = " FALLBACK-TO-BASELINE" if result.get("reconstruction_fallback_reason") else ""

    return {
        "method": method_name,
        "shorelines": result["shorelines"],
        "display_field": water_score_map_used,
        "display_label": display_label,
        "display_range": (0.0, 1.0),
        "title": (
            f"{title_prefix} (conf={overall_confidence:.2f})"
            f"{uncertainty_suffix}{fallback_suffix}"
        ),
        "reconstruction": confidence,
        "reconstruction_applied": result.get("reconstruction_applied", False),
        "reconstruction_mode": "cloud_dem_tide",
        "reconstruction_report": result.get("report", ""),
        "reconstruction_fallback_reason": result.get("reconstruction_fallback_reason"),
        "reconstruction_segment_filtering": result.get("reconstruction_segment_filtering"),
        "reconstruction_zone_mask": result.get("reconstruction_zone_mask"),
        "reconstruction_gap_info": result.get("reconstruction_gap_info"),
    }

def _deduplicate_segment_coords(coords):
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 2:
        return coords
    keep = np.ones(coords.shape[0], dtype=bool)
    keep[1:] = np.any(np.abs(np.diff(coords, axis=0)) > 1e-6, axis=1)
    return coords[keep]


def _orient_for_bridge(seg_a, seg_b, mode):
    if mode == "end_start":
        return seg_a, seg_b
    if mode == "end_end":
        return seg_a, seg_b[::-1].copy()
    if mode == "start_start":
        return seg_a[::-1].copy(), seg_b
    if mode == "start_end":
        return seg_a[::-1].copy(), seg_b[::-1].copy()
    raise ValueError(f"Unsupported bridge mode: {mode}")


def _sample_mask_ratio_along_coords(mask, coords, step_px=1.0):
    mask = np.asarray(mask, dtype=bool)
    coords = np.asarray(coords, dtype=np.float32)
    if mask.size == 0 or coords.ndim != 2 or coords.shape[0] < 2:
        return 0.0

    samples = []
    for start, end in zip(coords[:-1], coords[1:]):
        distance = float(np.linalg.norm(end - start))
        count = max(2, int(np.ceil(distance / max(float(step_px), 1e-3))) + 1)
        xs = np.linspace(start[0], end[0], count)
        ys = np.linspace(start[1], end[1], count)
        cols = np.clip(np.rint(xs).astype(int), 0, mask.shape[1] - 1)
        rows = np.clip(np.rint(ys).astype(int), 0, mask.shape[0] - 1)
        samples.append(mask[rows, cols])
    if not samples:
        return 0.0
    return float(np.mean(np.concatenate(samples)))


def _sample_array_at_coords(array, coords):
    array = np.asarray(array)
    coords = np.asarray(coords, dtype=np.float32)
    cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, array.shape[1] - 1)
    rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, array.shape[0] - 1)
    return array[rows, cols]


def _shoreline_transition_supported_vertices(
    coords,
    score_field,
    clear_mask,
    *,
    offsets_px=(5.0, 10.0, 15.0),
    low_threshold=0.42,
    high_threshold=0.58,
):
    coords = np.asarray(coords, dtype=np.float32)
    score_field = np.asarray(score_field, dtype=np.float32)
    clear_mask = np.asarray(clear_mask, dtype=bool)
    if coords.ndim != 2 or coords.shape[0] < 3 or score_field.size == 0 or clear_mask.size == 0:
        return np.ones(coords.shape[0], dtype=bool)

    previous_coords = np.vstack([coords[0], coords[:-1]])
    next_coords = np.vstack([coords[1:], coords[-1]])
    tangents = next_coords - previous_coords
    tangent_norms = np.linalg.norm(tangents, axis=1)
    valid_tangent = tangent_norms > 1e-6
    normals = np.zeros_like(coords, dtype=np.float32)
    normals[valid_tangent, 0] = -tangents[valid_tangent, 1] / tangent_norms[valid_tangent]
    normals[valid_tangent, 1] = tangents[valid_tangent, 0] / tangent_norms[valid_tangent]

    supported = np.zeros(coords.shape[0], dtype=bool)
    for offset_px in offsets_px:
        offset = normals * float(offset_px)
        left_coords = coords + offset
        right_coords = coords - offset
        left_score = _sample_array_at_coords(score_field, left_coords)
        right_score = _sample_array_at_coords(score_field, right_coords)
        left_clear = _sample_array_at_coords(clear_mask, left_coords)
        right_clear = _sample_array_at_coords(clear_mask, right_coords)
        valid_pair = left_clear & right_clear & np.isfinite(left_score) & np.isfinite(right_score)
        contrast = (
            ((left_score >= float(high_threshold)) & (right_score <= float(low_threshold)))
            | ((right_score >= float(high_threshold)) & (left_score <= float(low_threshold)))
        )
        supported |= valid_pair & contrast
    return supported


def _rasterize_shoreline_vertices(shorelines, shape):
    mask = np.zeros(shape, dtype=bool)
    for segment in shorelines or []:
        coords = np.asarray(segment, dtype=np.float32)
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, shape[1] - 1)
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, shape[0] - 1)
        mask[rows, cols] = True
    return mask


def _transition_support_mask(score_field, clear_mask, radius_px=8.0, threshold=0.5):
    score_field = np.asarray(score_field, dtype=np.float32)
    clear_mask = np.asarray(clear_mask, dtype=bool)
    valid = clear_mask & np.isfinite(score_field)
    if score_field.size == 0 or not np.any(valid):
        return np.zeros_like(clear_mask, dtype=bool)

    water = (score_field >= float(threshold)) & valid
    land = (score_field < float(threshold)) & valid
    if not np.any(water) or not np.any(land):
        return np.zeros_like(clear_mask, dtype=bool)

    water_distance = distance_transform_edt(~water)
    land_distance = distance_transform_edt(~land)
    return valid & (water_distance <= float(radius_px)) & (land_distance <= float(radius_px))


def _split_reference_segments_by_mask(
    guide_shorelines,
    allowed_mask,
    min_points=16,
):
    allowed_mask = np.asarray(allowed_mask, dtype=bool)
    pieces = []
    for segment in guide_shorelines or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < int(min_points):
            continue

        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, allowed_mask.shape[1] - 1)
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, allowed_mask.shape[0] - 1)
        keep = allowed_mask[rows, cols]

        start = None
        for idx, value in enumerate(keep):
            if value and start is None:
                start = idx
            is_last = idx == len(keep) - 1
            if start is not None and ((not value) or is_last):
                end = idx + 1 if value and is_last else idx
                piece = _deduplicate_segment_coords(coords[start:end])
                if piece.shape[0] >= int(min_points):
                    pieces.append(piece)
                start = None
    return pieces


def _filter_segments_by_anchor_distance(segments, distance_to_existing, max_anchor_distance_px):
    filtered = []
    dropped = 0
    for segment in segments or []:
        coords = np.asarray(segment, dtype=np.float32)
        if coords.ndim != 2 or coords.shape[0] < 2:
            dropped += 1
            continue
        endpoints = np.vstack([coords[0], coords[-1]])
        endpoint_distances = _sample_array_at_coords(distance_to_existing, endpoints)
        if float(np.min(endpoint_distances)) <= float(max_anchor_distance_px):
            filtered.append(coords)
        else:
            dropped += 1
    return filtered, dropped


def _filter_segments_by_local_water_openness(
    segments,
    water_mask,
    *,
    radius_px=70,
    min_mean_water_fraction=0.38,
):
    water_mask = np.asarray(water_mask, dtype=bool)
    if water_mask.size == 0:
        return list(segments or []), 0

    window_size = max(3, int(radius_px) * 2 + 1)
    local_water_fraction = uniform_filter(
        water_mask.astype(np.float32),
        size=window_size,
        mode="nearest",
    )
    kept = []
    dropped = 0
    for segment in segments or []:
        coords = np.asarray(segment, dtype=np.float32)
        if coords.ndim != 2 or coords.shape[0] < 2:
            dropped += 1
            continue
        mean_fraction = float(np.mean(_sample_array_at_coords(local_water_fraction, coords)))
        if mean_fraction >= float(min_mean_water_fraction):
            kept.append(coords)
        else:
            dropped += 1
    return kept, dropped


def _dilate_mask(mask, radius_px):
    mask = np.asarray(mask, dtype=bool)
    radius_px = int(max(radius_px, 0))
    if radius_px <= 0 or not np.any(mask):
        return mask
    return morphology.binary_dilation(mask, morphology.disk(radius_px))


def _bridge_shorelines_with_guide(
    shorelines,
    guide_shorelines,
    cloud_mask,
    profile=None,
    max_endpoint_distance_m=450.0,
    max_bridge_length_m=3000.0,
    min_cloud_bridge_ratio=0.05,
    clear_support_mask=None,
    max_unsupported_clear_ratio=0.30,
    min_clear_ratio_for_support_check=0.35,
):
    refined = [
        _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        for segment in (shorelines or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    guides = [
        _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        for segment in (guide_shorelines or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    metadata = {
        "applied": False,
        "reason": None,
        "input_segments": len(refined),
        "output_segments": len(refined),
        "guide_segments": len(guides),
        "merged_pairs": 0,
        "mean_cloud_bridge_ratio": 0.0,
        "mean_bridge_length_m": 0.0,
        "max_bridge_length_used_m": 0.0,
        "max_endpoint_distance_m": float(max_endpoint_distance_m),
        "max_bridge_length_m": float(max_bridge_length_m),
        "min_cloud_bridge_ratio": float(min_cloud_bridge_ratio),
        "max_unsupported_clear_ratio": float(max_unsupported_clear_ratio),
        "min_clear_ratio_for_support_check": float(min_clear_ratio_for_support_check),
        "dropped_unsupported_clear_bridges": 0,
        "mean_unsupported_clear_ratio": 0.0,
        "bridge_events": [],
    }
    if len(refined) < 2 or not guides:
        metadata["reason"] = "No target/guide segments available for guided bridging."
        return {"shorelines": refined, "metadata": metadata}

    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    if clear_support_mask is not None:
        clear_support_mask = np.asarray(clear_support_mask, dtype=bool)
        unsupported_clear_mask = (~cloud_mask) & (~clear_support_mask)
        clear_path_mask = ~cloud_mask
    else:
        unsupported_clear_mask = None
        clear_path_mask = None

    pixel_size_m = estimate_profile_pixel_size(profile) if profile is not None else 1.0
    max_endpoint_distance_px = float(max_endpoint_distance_m) / max(pixel_size_m, 1e-6)
    max_bridge_length_px = float(max_bridge_length_m) / max(pixel_size_m, 1e-6)
    guide_lines = []
    for guide in guides:
        line = LineString(guide)
        if line.length > 0:
            guide_lines.append(line)
    if not guide_lines:
        metadata["reason"] = "Guide segments were too short for bridging."
        return {"shorelines": refined, "metadata": metadata}

    cloud_ratios = []
    bridge_lengths_m = []
    unsupported_clear_ratios = []
    merged_any = True
    while merged_any and len(refined) > 1:
        merged_any = False
        best = None
        for idx_a in range(len(refined)):
            for idx_b in range(idx_a + 1, len(refined)):
                for mode, point_a, point_b in (
                    ("end_start", refined[idx_a][-1], refined[idx_b][0]),
                    ("end_end", refined[idx_a][-1], refined[idx_b][-1]),
                    ("start_start", refined[idx_a][0], refined[idx_b][0]),
                    ("start_end", refined[idx_a][0], refined[idx_b][-1]),
                ):
                    oriented_a, oriented_b = _orient_for_bridge(refined[idx_a], refined[idx_b], mode)
                    p0 = np.asarray(oriented_a[-1], dtype=np.float32)
                    p1 = np.asarray(oriented_b[0], dtype=np.float32)
                    for guide_index, guide_line in enumerate(guide_lines, start=1):
                        point0 = Point(float(p0[0]), float(p0[1]))
                        point1 = Point(float(p1[0]), float(p1[1]))
                        endpoint_distance = max(guide_line.distance(point0), guide_line.distance(point1))
                        if endpoint_distance > max_endpoint_distance_px:
                            continue

                        dist0 = guide_line.project(point0)
                        dist1 = guide_line.project(point1)
                        bridge_length = abs(float(dist1 - dist0))
                        if bridge_length <= 0 or bridge_length > max_bridge_length_px:
                            continue

                        bridge_geom = substring(guide_line, dist0, dist1)
                        if bridge_geom.geom_type != "LineString" or len(bridge_geom.coords) < 2:
                            continue
                        bridge_coords = np.asarray(bridge_geom.coords, dtype=np.float32)
                        if np.linalg.norm(bridge_coords[0] - p0) > np.linalg.norm(bridge_coords[-1] - p0):
                            bridge_coords = bridge_coords[::-1].copy()

                        bridge_path = _deduplicate_segment_coords(np.vstack([p0, bridge_coords, p1]))
                        cloud_ratio = _sample_mask_ratio_along_coords(cloud_mask, bridge_path)
                        if cloud_ratio < float(min_cloud_bridge_ratio):
                            continue

                        unsupported_clear_ratio = 0.0
                        if unsupported_clear_mask is not None:
                            clear_ratio = _sample_mask_ratio_along_coords(clear_path_mask, bridge_path)
                            if clear_ratio >= float(min_clear_ratio_for_support_check):
                                unsupported_ratio = _sample_mask_ratio_along_coords(
                                    unsupported_clear_mask,
                                    bridge_path,
                                )
                                unsupported_clear_ratio = float(unsupported_ratio / max(clear_ratio, 1e-6))
                                if unsupported_clear_ratio > float(max_unsupported_clear_ratio):
                                    metadata["dropped_unsupported_clear_bridges"] += 1
                                    continue

                        score = (unsupported_clear_ratio, -cloud_ratio, bridge_length, endpoint_distance)
                        if best is None or score < best["score"]:
                            best = {
                                "score": score,
                                "idx_a": idx_a,
                                "idx_b": idx_b,
                                "seg_a": oriented_a,
                                "seg_b": oriented_b,
                                "bridge": bridge_path,
                                "cloud_ratio": cloud_ratio,
                                "bridge_length_m": bridge_length * pixel_size_m,
                                "endpoint_distance_m": endpoint_distance * pixel_size_m,
                                "guide_index": guide_index,
                                "unsupported_clear_ratio": unsupported_clear_ratio,
                            }

        if best is None:
            break

        bridge = best["bridge"]
        merged = _deduplicate_segment_coords(np.vstack([best["seg_a"], bridge[1:-1], best["seg_b"]]))
        idx_a = best["idx_a"]
        idx_b = best["idx_b"]
        refined = [
            refined[idx]
            for idx in range(len(refined))
            if idx not in (idx_a, idx_b)
        ] + [merged]
        cloud_ratios.append(best["cloud_ratio"])
        bridge_lengths_m.append(best["bridge_length_m"])
        unsupported_clear_ratios.append(best["unsupported_clear_ratio"])
        metadata["merged_pairs"] += 1
        metadata["bridge_events"].append(
            {
                "event_id": f"bridge_{len(metadata['bridge_events']) + 1:03d}",
                "decision": "ACCEPTED_GUIDE_BRIDGE",
                "guide_segment_id": f"reference_segment_{best['guide_index']:03d}",
                "input_segment_indices": [int(idx_a), int(idx_b)],
                "endpoint_distance_m": float(best["endpoint_distance_m"]),
                "bridge_length_m": float(best["bridge_length_m"]),
                "cloud_ratio": float(best["cloud_ratio"]),
                "unsupported_clear_ratio": float(best["unsupported_clear_ratio"]),
                "criteria": {
                    "max_endpoint_distance_m": float(max_endpoint_distance_m),
                    "max_bridge_length_m": float(max_bridge_length_m),
                    "min_cloud_bridge_ratio": float(min_cloud_bridge_ratio),
                    "max_unsupported_clear_ratio": float(max_unsupported_clear_ratio),
                },
            }
        )
        merged_any = True

    refined.sort(key=lambda item: len(item), reverse=True)
    metadata["output_segments"] = len(refined)
    if cloud_ratios:
        metadata["applied"] = True
        metadata["mean_cloud_bridge_ratio"] = float(np.mean(cloud_ratios))
        metadata["mean_bridge_length_m"] = float(np.mean(bridge_lengths_m))
        metadata["max_bridge_length_used_m"] = float(np.max(bridge_lengths_m))
        metadata["mean_unsupported_clear_ratio"] = float(np.mean(unsupported_clear_ratios))
    else:
        metadata["reason"] = "No guide path met endpoint distance/cloud bridge criteria."
    return {"shorelines": refined, "metadata": metadata}


def _reference_tidal_dynamics_metadata(
    reference_metadata,
    *,
    normalized_reference_metadata=None,
    max_reference_tide_delta_m=1.0,
):
    reference_metadata = reference_metadata or {}
    target_tide = reference_metadata.get("target_tide_level_m")
    reference_tide = reference_metadata.get("tide_level_m")
    normalized_reference_metadata = normalized_reference_metadata or {}
    metadata = {
        "checked": False,
        "compatible": True,
        "reason": None,
        "target_tide_level_m": None,
        "reference_tide_level_m": None,
        "tide_delta_abs_m": None,
        "max_reference_tide_delta_m": float(max_reference_tide_delta_m),
        "target_tide_valid": reference_metadata.get("target_tide_valid"),
        "reference_tide_valid": reference_metadata.get("tide_valid"),
        "tide_method": reference_metadata.get("tide_method") or reference_metadata.get("target_tide_method"),
        "target_tide_source": reference_metadata.get("target_tide_source"),
        "reference_tide_source": reference_metadata.get("tide_source"),
        "target_tide_source_quality": reference_metadata.get("target_tide_source_quality"),
        "reference_tide_source_quality": reference_metadata.get("tide_source_quality"),
        "target_tide_reference_datum": reference_metadata.get("target_tide_reference_datum"),
        "reference_tide_reference_datum": reference_metadata.get("tide_reference_datum"),
        "reference_tide_normalization": normalized_reference_metadata,
        "estimated_horizontal_shift_m": normalized_reference_metadata.get("mean_abs_shift_m"),
        "max_estimated_horizontal_shift_m": normalized_reference_metadata.get("max_theoretical_shift_m"),
        "points_clipped_to_max_shift": int(normalized_reference_metadata.get("points_clipped_to_max_shift", 0) or 0),
    }
    if target_tide is None or reference_tide is None:
        metadata["reason"] = "Target/reference tide metadata unavailable; temporal guide remains allowed."
        return metadata

    target_valid = bool(reference_metadata.get("target_tide_valid", True))
    reference_valid = bool(reference_metadata.get("tide_valid", True))
    metadata["checked"] = True
    metadata["target_tide_level_m"] = float(target_tide)
    metadata["reference_tide_level_m"] = float(reference_tide)
    metadata["tide_delta_abs_m"] = abs(float(target_tide) - float(reference_tide))
    if not target_valid or not reference_valid:
        metadata["compatible"] = False
        metadata["reason"] = "Target/reference tide prediction is invalid; clear temporal backfill is disabled."
    elif normalized_reference_metadata.get("enabled") and normalized_reference_metadata.get("applied", False):
        metadata["compatible"] = bool(normalized_reference_metadata.get("geometry_compatible", True))
        metadata["reason"] = normalized_reference_metadata.get("geometry_reason") or (
            "Reference shoreline was normalized to the target tide before supplementation."
        )
    elif normalized_reference_metadata.get("enabled") and not normalized_reference_metadata.get("applied", False):
        metadata["compatible"] = metadata["tide_delta_abs_m"] <= float(max_reference_tide_delta_m)
        metadata["reason"] = normalized_reference_metadata.get("reason") or (
            "Reference shoreline could not be normalized; falling back to tide-delta screening."
        )
    elif metadata["tide_delta_abs_m"] > float(max_reference_tide_delta_m):
        metadata["compatible"] = False
        metadata["reason"] = (
            "Target/reference tide difference exceeds the allowed threshold; "
            "clear temporal backfill is disabled."
        )
    else:
        metadata["reason"] = "Target/reference tide difference is within the allowed threshold."
    return metadata


def _apply_temporal_reference_guide(
    results,
    scene_inputs,
    reference_result=None,
    *,
    reference_metadata=None,
    datum_correction_config=None,
    target_method=None,
    metadata_key="temporal_reference_guide",
    max_endpoint_distance_m=450.0,
    max_bridge_length_m=2500.0,
    min_cloud_bridge_ratio=0.20,
    supplement_min_points=24,
    missing_distance_px=25.0,
    allow_clear_supplement=False,
    max_supplement_anchor_distance_m=1200.0,
    cloud_influence_buffer_px=18,
    post_supplement_max_bridge_length_m=1800.0,
    post_supplement_min_cloud_ratio=0.08,
    clear_supplement_openness_radius_px=None,
    clear_supplement_min_mean_water_fraction=None,
    max_reference_tide_delta_m=1.0,
):
    if reference_result is None:
        return results

    target_method = target_method or (
        "awei_reconstructed"
        if "awei_reconstructed" in results
        else "awei"
    )
    target = results.get(target_method)
    if target is None:
        return results

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return results

    normalized_reference_result, reference_tide_normalization = _normalize_reference_result_to_target_tide(
        reference_result,
        scene_inputs,
        reference_metadata or {},
        datum_correction_config=datum_correction_config,
    )
    reference_shorelines = (normalized_reference_result or {}).get("shorelines", [])
    target_shorelines = target.get("shorelines", [])
    metadata = {
        "applied": False,
        "reason": None,
        "target_method": target_method,
        "input_segments": len(target_shorelines),
        "reference_segments": len(reference_shorelines),
        "output_segments": len(target_shorelines),
        "supplement_segments": 0,
        "cloud_supplement_segments": 0,
        "clear_transition_supplement_segments": 0,
        "missing_distance_px": float(missing_distance_px),
        "allow_clear_supplement": bool(allow_clear_supplement),
        "max_supplement_anchor_distance_m": float(max_supplement_anchor_distance_m),
        "cloud_influence_buffer_px": int(cloud_influence_buffer_px),
        "dropped_unanchored_supplement_segments": 0,
        "dropped_low_openness_clear_supplement_segments": 0,
        "dropped_tide_mismatched_clear_supplement_segments": 0,
        "candidate_supplement_segments": 0,
        "gap_decisions": [],
        "segment_provenance": [],
        "provenance_scope": "RUNTIME_TEMPORAL_GUIDE_DECISION_TRACE",
        "reference": reference_metadata or {},
        "reference_tide_normalization": reference_tide_normalization,
    }
    if not reference_shorelines:
        metadata["reason"] = "Reference scene produced no shoreline guide segments."
        updated = dict(target)
        postprocess = dict(updated.get("postprocess") or {})
        postprocess[metadata_key] = metadata
        updated["postprocess"] = postprocess
        results = dict(results)
        results[target_method] = updated
        return results

    reconstruction_zone_mask = np.asarray(
        target.get("reconstruction_zone_mask", np.zeros_like(clear_mask, dtype=bool)),
        dtype=bool,
    )
    cloud_mask = ~clear_mask
    bridge_mask = cloud_mask | reconstruction_zone_mask
    display_field = np.asarray(target.get("display_field", scene_inputs.get("water_score")), dtype=np.float32)
    observed_transition_support = _dilate_mask(
        _transition_support_mask(display_field, clear_mask, radius_px=10.0, threshold=0.5),
        18,
    )
    tidal_dynamics = _reference_tidal_dynamics_metadata(
        reference_metadata,
        normalized_reference_metadata=reference_tide_normalization,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    metadata["tidal_dynamics"] = tidal_dynamics
    allow_clear_supplement = bool(allow_clear_supplement and tidal_dynamics.get("compatible", True))
    metadata["allow_clear_supplement"] = bool(allow_clear_supplement)

    bridge = _bridge_shorelines_with_guide(
        target_shorelines,
        reference_shorelines,
        cloud_mask=bridge_mask,
        profile=scene_inputs.get("profile"),
        max_endpoint_distance_m=max_endpoint_distance_m,
        max_bridge_length_m=max_bridge_length_m,
        min_cloud_bridge_ratio=min_cloud_bridge_ratio,
        clear_support_mask=observed_transition_support,
        max_unsupported_clear_ratio=0.30,
    )
    current_shorelines = bridge["shorelines"]
    metadata["bridge"] = bridge["metadata"]
    metadata["gap_decisions"].extend(
        {
            **event,
            "stage": "INITIAL_TARGET_GUIDE_BRIDGE",
        }
        for event in bridge["metadata"].get("bridge_events", [])
    )

    existing_mask = _rasterize_shoreline_vertices(current_shorelines, clear_mask.shape)
    if np.any(existing_mask):
        distance_to_existing = distance_transform_edt(~existing_mask)
    else:
        distance_to_existing = np.full(clear_mask.shape, np.inf, dtype=np.float32)

    missing_mask = distance_to_existing >= float(missing_distance_px)
    cloud_supplement_mask = bridge_mask & missing_mask
    if allow_clear_supplement:
        transition_mask = _transition_support_mask(display_field, clear_mask, radius_px=8.0, threshold=0.5)
        clear_transition_supplement_mask = clear_mask & transition_mask & missing_mask
    else:
        clear_transition_supplement_mask = np.zeros_like(clear_mask, dtype=bool)
    supplement_mask = cloud_supplement_mask | clear_transition_supplement_mask

    candidate_supplements = _split_reference_segments_by_mask(
        reference_shorelines,
        supplement_mask,
        min_points=supplement_min_points,
    )
    metadata["candidate_supplement_segments"] = len(candidate_supplements)
    supplements = candidate_supplements
    pixel_size_m = estimate_profile_pixel_size(scene_inputs.get("profile"))
    max_anchor_distance_px = float(max_supplement_anchor_distance_m) / max(pixel_size_m, 1e-6)
    supplements, dropped_unanchored = _filter_segments_by_anchor_distance(
        supplements,
        distance_to_existing,
        max_anchor_distance_px=max_anchor_distance_px,
    )
    dropped_low_openness_clear = 0
    dropped_tide_mismatched_clear = 0
    if (
        supplements
        and not tidal_dynamics.get("compatible", True)
        and np.any(clear_transition_supplement_mask)
    ):
        kept_supplements = []
        for segment in supplements:
            if _sample_mask_ratio_along_coords(clear_transition_supplement_mask, segment) >= 0.5:
                dropped_tide_mismatched_clear += 1
            else:
                kept_supplements.append(segment)
        supplements = kept_supplements

    if (
        allow_clear_supplement
        and supplements
        and clear_supplement_openness_radius_px is not None
        and clear_supplement_min_mean_water_fraction is not None
    ):
        display_field = np.asarray(target.get("display_field", scene_inputs.get("water_score")), dtype=np.float32)
        target_water_mask = display_field >= 0.5
        filtered_supplements = []
        for segment in supplements:
            is_clear_supplement = _sample_mask_ratio_along_coords(
                clear_transition_supplement_mask,
                segment,
            ) >= 0.5
            if not is_clear_supplement:
                filtered_supplements.append(segment)
                continue
            kept, dropped = _filter_segments_by_local_water_openness(
                [segment],
                target_water_mask,
                radius_px=clear_supplement_openness_radius_px,
                min_mean_water_fraction=clear_supplement_min_mean_water_fraction,
            )
            dropped_low_openness_clear += int(dropped)
            filtered_supplements.extend(kept)
        supplements = filtered_supplements
    if supplements:
        current_shorelines = list(current_shorelines) + supplements
        current_shorelines.sort(key=lambda item: len(item), reverse=True)

    cloud_influence_mask = _dilate_mask(bridge_mask, cloud_influence_buffer_px)
    post_bridge = _bridge_shorelines_with_guide(
        current_shorelines,
        reference_shorelines,
        cloud_mask=cloud_influence_mask,
        profile=scene_inputs.get("profile"),
        max_endpoint_distance_m=max_endpoint_distance_m,
        max_bridge_length_m=post_supplement_max_bridge_length_m,
        min_cloud_bridge_ratio=post_supplement_min_cloud_ratio,
        clear_support_mask=observed_transition_support,
        max_unsupported_clear_ratio=0.30,
    )
    if post_bridge["metadata"].get("applied", False):
        current_shorelines = post_bridge["shorelines"]
    metadata["post_supplement_bridge"] = post_bridge["metadata"]
    metadata["gap_decisions"].extend(
        {
            **event,
            "stage": "POST_SUPPLEMENT_GUIDE_BRIDGE",
        }
        for event in post_bridge["metadata"].get("bridge_events", [])
    )

    metadata["supplement_segments"] = len(supplements)
    metadata["dropped_unanchored_supplement_segments"] = int(dropped_unanchored)
    metadata["dropped_low_openness_clear_supplement_segments"] = int(dropped_low_openness_clear)
    metadata["dropped_tide_mismatched_clear_supplement_segments"] = int(dropped_tide_mismatched_clear)
    metadata["cloud_supplement_segments"] = sum(
        _sample_mask_ratio_along_coords(cloud_supplement_mask, segment) >= 0.5
        for segment in supplements
    )
    metadata["clear_transition_supplement_segments"] = sum(
        _sample_mask_ratio_along_coords(clear_transition_supplement_mask, segment) >= 0.5
        for segment in supplements
    )
    for supplement_index, segment in enumerate(supplements, start=1):
        cloud_ratio = _sample_mask_ratio_along_coords(cloud_supplement_mask, segment)
        clear_ratio = _sample_mask_ratio_along_coords(clear_transition_supplement_mask, segment)
        source_class = (
            "REFERENCE_SUPPLEMENT_CLOUD"
            if cloud_ratio >= 0.5
            else "REFERENCE_SUPPLEMENT_CLEAR_TRANSITION"
            if clear_ratio >= 0.5
            else "REFERENCE_SUPPLEMENT_MIXED"
        )
        anchor_distances = _sample_array_at_coords(distance_to_existing, segment)
        metadata["gap_decisions"].append(
            {
                "event_id": f"supplement_{supplement_index:03d}",
                "stage": "REFERENCE_SUPPLEMENT_FILTER",
                "decision": "ACCEPTED_REFERENCE_SUPPLEMENT",
                "source_class": source_class,
                "reference_segment_id": f"reference_segment_{supplement_index:03d}",
                "cloud_ratio": float(cloud_ratio),
                "clear_transition_ratio": float(clear_ratio),
                "max_anchor_distance_m": float(np.nanmax(anchor_distances) * pixel_size_m)
                if anchor_distances.size and np.any(np.isfinite(anchor_distances))
                else 0.0,
                "criteria": {
                    "min_points": int(supplement_min_points),
                    "max_supplement_anchor_distance_m": float(max_supplement_anchor_distance_m),
                    "allow_clear_supplement": bool(allow_clear_supplement),
                },
            }
        )
    for dropped_index in range(int(dropped_unanchored)):
        metadata["gap_decisions"].append(
            {
                "event_id": f"supplement_rejected_anchor_{dropped_index + 1:03d}",
                "stage": "REFERENCE_SUPPLEMENT_FILTER",
                "decision": "REJECTED_REFERENCE_SUPPLEMENT",
                "reason": "ANCHOR_DISTANCE_EXCEEDED",
                "criteria": {"max_supplement_anchor_distance_m": float(max_supplement_anchor_distance_m)},
            }
        )
    for dropped_index in range(int(dropped_tide_mismatched_clear)):
        metadata["gap_decisions"].append(
            {
                "event_id": f"supplement_rejected_tide_{dropped_index + 1:03d}",
                "stage": "REFERENCE_SUPPLEMENT_FILTER",
                "decision": "REJECTED_REFERENCE_SUPPLEMENT",
                "reason": "TIDE_MISMATCHED_CLEAR_TRANSITION",
            }
        )
    for dropped_index in range(int(dropped_low_openness_clear)):
        metadata["gap_decisions"].append(
            {
                "event_id": f"supplement_rejected_openness_{dropped_index + 1:03d}",
                "stage": "REFERENCE_SUPPLEMENT_FILTER",
                "decision": "REJECTED_REFERENCE_SUPPLEMENT",
                "reason": "LOW_LOCAL_WATER_OPENNESS",
            }
    )
    metadata["output_segments"] = len(current_shorelines)
    target_support_mask = _dilate_mask(
        _rasterize_shoreline_vertices(target_shorelines, clear_mask.shape),
        2,
    )
    segment_provenance = []
    for segment_index, segment in enumerate(current_shorelines, start=1):
        coords = np.asarray(segment, dtype=np.float32)
        target_ratio = _sample_mask_ratio_along_coords(target_support_mask, coords)
        cloud_ratio = _sample_mask_ratio_along_coords(bridge_mask, coords)
        clear_transition_ratio = _sample_mask_ratio_along_coords(
            clear_transition_supplement_mask,
            coords,
        )
        if target_ratio >= 0.75 and cloud_ratio < 0.25:
            source_class = "OBSERVED_TARGET"
            source_scene_role = "target"
        elif cloud_ratio >= 0.50:
            source_class = "REFERENCE_RECONSTRUCTED_CLOUD"
            source_scene_role = "reference"
        elif clear_transition_ratio >= 0.50:
            source_class = "REFERENCE_RECONSTRUCTED_CLEAR_TRANSITION"
            source_scene_role = "reference"
        else:
            source_class = "MIXED_TARGET_REFERENCE"
            source_scene_role = "target_and_reference"
        segment_provenance.append(
            {
                "segment_id": f"temporal_segment_{segment_index:03d}",
                "source_class": source_class,
                "source_scene_role": source_scene_role,
                "vertex_count": int(len(coords)),
                "target_support_ratio": float(target_ratio),
                "cloud_influence_ratio": float(cloud_ratio),
                "clear_transition_ratio": float(clear_transition_ratio),
                "decision": "RETAINED_IN_TEMPORAL_OUTPUT",
                "normalization_stage": (
                    "REFERENCE_TO_TARGET_TIDE"
                    if reference_tide_normalization.get("applied")
                    else "NONE"
                ),
            }
        )
    metadata["segment_provenance"] = segment_provenance
    metadata["applied"] = bool(
        bridge["metadata"].get("applied", False)
        or supplements
        or post_bridge["metadata"].get("applied", False)
    )
    if not metadata["applied"]:
        metadata["reason"] = "Reference guide did not bridge or supplement any missing shoreline."

    updated = dict(target)
    updated["shorelines"] = current_shorelines
    title = updated.get("title", target_method)
    suffix = " + Temporal reference morphology"
    if metadata["applied"] and suffix not in title:
        updated["title"] = f"{title}{suffix}"
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = metadata
    postprocess["final_output_segments"] = len(current_shorelines)
    updated["postprocess"] = postprocess

    results = dict(results)
    results[target_method] = updated
    return results


def _build_temporal_water_score_candidate(
    scene_inputs,
    awei_result,
    temporal_reference_result=None,
    *,
    temporal_reference_metadata=None,
    max_reference_tide_delta_m=1.0,
):
    if temporal_reference_result is None:
        return None

    candidate_seed = dict(awei_result)
    candidate_seed["shorelines"] = list(awei_result.get("shorelines", []))
    candidate_seed["postprocess"] = dict(awei_result.get("postprocess") or {})
    candidate_seed = _remove_temporal_seed_cloud_edge_runs(
        candidate_seed,
        scene_inputs,
    )
    guided_results = _apply_temporal_reference_guide(
        {"awei": candidate_seed},
        scene_inputs,
        temporal_reference_result,
        reference_metadata=temporal_reference_metadata,
        datum_correction_config=scene_inputs.get("datum_correction_config"),
        target_method="awei",
        metadata_key="temporal_reference_guide",
        max_reference_tide_delta_m=max_reference_tide_delta_m,
        **DEFAULT_TEMPORAL_REFERENCE_CONFIG["awei_candidate_guide"],
    )
    guided = guided_results.get("awei")
    if guided is None:
        return None

    temporal = dict(guided)
    postprocess = dict(temporal.get("postprocess") or {})
    temporal_guide = postprocess.get("temporal_reference_guide") or {}
    if not temporal_guide.get("applied", False):
        return None

    temporal["method"] = "awei_temporal"
    water_index_name = temporal.get("water_index_name") or "AWEI_sh"
    temporal["display_label"] = f"Temporal-guided {water_index_name} Water Score Map"
    temporal["title"] = f"{water_index_name} Water-Index Workflow + Temporal reference morphology"
    temporal["observed_clear_anchor_shorelines"] = [
        np.asarray(segment, dtype=np.float32).copy()
        for segment in awei_result.get("shorelines", [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    postprocess["source_method"] = "awei"
    postprocess["final_output_segments"] = len(temporal.get("shorelines", []))
    temporal["postprocess"] = postprocess
    temporal = _apply_final_temporal_gap_bridge(
        temporal,
        scene_inputs,
        temporal_reference_result,
        temporal_reference_metadata=temporal_reference_metadata,
        datum_correction_config=scene_inputs.get("datum_correction_config"),
        **DEFAULT_TEMPORAL_REFERENCE_CONFIG["final_gap_bridge"],
    )
    temporal = _prune_short_shoreline_branches(
        temporal,
        min_points=DEFAULT_TEMPORAL_REFERENCE_CONFIG["temporal_candidate_min_points_after_bridge"],
    )
    return temporal


def _remove_temporal_seed_cloud_edge_runs(
    result,
    scene_inputs,
    *,
    cloud_buffer_px=8,
    min_run_points=12,
    min_piece_points=120,
):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return result

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    score_field = np.asarray(result.get("display_field", scene_inputs.get("water_score")), dtype=np.float32)
    filtered = []
    removed_runs = 0
    removed_points = 0
    split_segments = 0

    for segment in result.get("shorelines", []):
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        transition_supported = _shoreline_transition_supported_vertices(
            coords,
            score_field,
            clear_mask,
        )
        edge_vertices = cloud_influence[rows, cols] & (~transition_supported)
        remove = np.zeros(coords.shape[0], dtype=bool)
        for start, end in _true_runs(edge_vertices):
            run_points = end - start
            if run_points < int(min_run_points):
                continue
            remove[start:end] = True
            removed_runs += 1
            removed_points += int(run_points)

        if not np.any(remove):
            filtered.append(coords)
            continue

        before_count = len(filtered)
        keep = ~remove
        start = None
        for idx, value in enumerate(keep):
            if value and start is None:
                start = idx
            is_last = idx == keep.shape[0] - 1
            if start is not None and ((not value) or is_last):
                end = idx + 1 if value and is_last else idx
                piece = _deduplicate_segment_coords(coords[start:end])
                if piece.shape[0] >= int(min_piece_points):
                    filtered.append(piece)
                start = None
        if len(filtered) > before_count + 1:
            split_segments += 1

    if not filtered and result.get("shorelines"):
        return result

    updated = dict(result)
    updated["shorelines"] = filtered
    postprocess = dict(updated.get("postprocess") or {})
    postprocess["cloud_edge_temporal_seed_filter"] = {
        "applied": removed_runs > 0,
        "input_segments": len(result.get("shorelines", [])),
        "output_segments": len(filtered),
        "removed_runs": int(removed_runs),
        "removed_points": int(removed_points),
        "split_segments": int(split_segments),
        "cloud_buffer_px": int(cloud_buffer_px),
        "min_run_points": int(min_run_points),
        "min_piece_points": int(min_piece_points),
        "purpose": "remove unsupported cloud-edge score runs before temporal reference completion",
    }
    postprocess["final_output_segments"] = len(filtered)
    updated["postprocess"] = postprocess
    return updated


def _build_temporal_morphology_reconstruction_candidate(temporal_result):
    reconstructed = dict(temporal_result)
    reconstructed["method"] = "awei_reconstructed"
    reconstructed["display_label"] = "Reconstructed AWEI_sh Water Score Map"
    reconstructed["title"] = "Reconstructed AWEI_sh Water-Index Workflow + Temporal morphology"
    reconstructed["reconstruction"] = {
        "confidence": 0.82,
        "components": {
            "gap": 0.85,
            "geometry": 0.80,
            "dem": 0.80,
            "tide": 0.80,
            "slope": 0.80,
        },
        "flags": ["temporal_morphology_reconstruction"],
        "weights_used": {"temporal_reference": 1.0, "dem_regularization": 1.0},
        "high_uncertainty": False,
        "reasons": [],
    }
    reconstructed["reconstruction_applied"] = True
    reconstructed["reconstruction_mode"] = "temporal_morphology"
    reconstructed["reconstruction_report"] = (
        "Fast morphology reconstruction from temporal reference guidance, "
        "cloud-run cleanup, and coastal DEM regularization."
    )
    reconstructed["reconstruction_fallback_reason"] = None
    postprocess = dict(reconstructed.get("postprocess") or {})
    postprocess["reconstruction_source"] = {
        "mode": "temporal_morphology",
        "source_method": temporal_result.get("method"),
        "purpose": "final reconstructed shoreline outline",
    }
    reconstructed["postprocess"] = postprocess
    return reconstructed


def _prune_short_shoreline_branches(result, *, min_points=700, metadata_key="short_branch_pruning"):
    shorelines = [
        np.asarray(segment, dtype=np.float32)
        for segment in (result.get("shorelines") or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    metadata = {
        "applied": False,
        "input_segments": len(shorelines),
        "output_segments": len(shorelines),
        "dropped_segments": 0,
        "min_points": int(min_points),
        "dropped_segment_points": [],
    }
    if len(shorelines) <= 1:
        updated = dict(result)
        postprocess = dict(updated.get("postprocess") or {})
        postprocess[metadata_key] = metadata
        updated["postprocess"] = postprocess
        return updated

    kept = []
    dropped_points = []
    for segment in shorelines:
        if segment.shape[0] >= int(min_points):
            kept.append(segment)
        else:
            dropped_points.append(int(segment.shape[0]))

    if not kept:
        kept = [max(shorelines, key=lambda item: item.shape[0])]
        dropped_points = [
            int(segment.shape[0])
            for segment in shorelines
            if segment is not kept[0]
        ]

    kept.sort(key=lambda item: item.shape[0], reverse=True)
    metadata["applied"] = bool(dropped_points)
    metadata["output_segments"] = len(kept)
    metadata["dropped_segments"] = len(dropped_points)
    metadata["dropped_segment_points"] = dropped_points

    updated = dict(result)
    updated["shorelines"] = kept
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = metadata
    postprocess["final_output_segments"] = len(kept)
    updated["postprocess"] = postprocess
    return updated


def _apply_final_temporal_gap_bridge(
    result,
    scene_inputs,
    temporal_reference_result,
    *,
    temporal_reference_metadata=None,
    datum_correction_config=None,
    metadata_key="final_temporal_gap_bridge",
    cloud_influence_buffer_px=18,
):
    if temporal_reference_result is None:
        return result

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return result

    guide_result = temporal_reference_result
    guide_tide_normalization = None
    if temporal_reference_metadata is not None:
        guide_result, guide_tide_normalization = _normalize_reference_result_to_target_tide(
            temporal_reference_result,
            scene_inputs,
            temporal_reference_metadata,
            datum_correction_config=datum_correction_config,
        )

    display_field = np.asarray(result.get("display_field", scene_inputs.get("water_score")), dtype=np.float32)
    observed_transition_support = _dilate_mask(
        _transition_support_mask(display_field, clear_mask, radius_px=10.0, threshold=0.5),
        18,
    )
    cloud_influence = _dilate_mask(~clear_mask, cloud_influence_buffer_px)
    bridge = _bridge_shorelines_with_guide(
        result.get("shorelines", []),
        (guide_result or {}).get("shorelines", []),
        cloud_mask=cloud_influence,
        profile=scene_inputs.get("profile"),
        max_endpoint_distance_m=1200.0,
        max_bridge_length_m=9000.0,
        min_cloud_bridge_ratio=0.05,
        clear_support_mask=observed_transition_support,
        max_unsupported_clear_ratio=0.30,
    )
    bridge["metadata"]["cloud_influence_buffer_px"] = int(cloud_influence_buffer_px)
    if guide_tide_normalization is not None:
        bridge["metadata"]["guide_tide_normalization"] = guide_tide_normalization

    updated = dict(result)
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = bridge["metadata"]
    if bridge["metadata"].get("applied", False):
        updated["shorelines"] = bridge["shorelines"]
        postprocess["final_output_segments"] = len(bridge["shorelines"])
    updated["postprocess"] = postprocess
    updated = _regularize_cloud_near_closed_loops(updated, scene_inputs)
    return updated


def _extend_shoreline_endpoints_to_image_boundary(
    result,
    image_shape,
    *,
    max_extension_px=120.0,
    boundary_tolerance_px=3.0,
    tangent_window=24,
    step_px=1.0,
    metadata_key="image_boundary_completion",
):
    height, width = (int(image_shape[0]), int(image_shape[1]))
    extended = []
    completed_endpoints = 0
    max_extension_used_px = 0.0

    def _boundary_extension(endpoint, outward_direction):
        direction = _unit_vector(outward_direction)
        if direction is None:
            return None

        x, y = np.asarray(endpoint, dtype=np.float32)
        tolerance = float(boundary_tolerance_px)
        if (
            x <= tolerance
            or y <= tolerance
            or x >= width - 1 - tolerance
            or y >= height - 1 - tolerance
        ):
            return None

        intersections = []
        if direction[0] < -1e-6:
            intersections.append((0.0 - x) / direction[0])
        elif direction[0] > 1e-6:
            intersections.append(((width - 1.0) - x) / direction[0])
        if direction[1] < -1e-6:
            intersections.append((0.0 - y) / direction[1])
        elif direction[1] > 1e-6:
            intersections.append(((height - 1.0) - y) / direction[1])

        candidates = []
        for distance in intersections:
            if distance <= 0.0 or distance > float(max_extension_px):
                continue
            boundary_point = np.asarray(endpoint, dtype=np.float32) + direction * float(distance)
            bx, by = boundary_point
            if -tolerance <= bx <= width - 1 + tolerance and -tolerance <= by <= height - 1 + tolerance:
                boundary_point[0] = np.clip(boundary_point[0], 0.0, width - 1.0)
                boundary_point[1] = np.clip(boundary_point[1], 0.0, height - 1.0)
                candidates.append((float(distance), boundary_point))
        if not candidates:
            return None

        distance, boundary_point = min(candidates, key=lambda item: item[0])
        count = max(2, int(np.ceil(distance / max(float(step_px), 1e-6))) + 1)
        return np.linspace(endpoint, boundary_point, count, dtype=np.float32), distance

    for segment in result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        window = min(int(tangent_window), coords.shape[0] - 1)
        start_extension = _boundary_extension(
            coords[0],
            coords[0] - coords[window],
        )
        end_extension = _boundary_extension(
            coords[-1],
            coords[-1] - coords[-1 - window],
        )
        parts = []
        if start_extension is not None:
            start_coords, distance = start_extension
            parts.append(start_coords[::-1])
            completed_endpoints += 1
            max_extension_used_px = max(max_extension_used_px, distance)
        parts.append(coords)
        if end_extension is not None:
            end_coords, distance = end_extension
            parts.append(end_coords)
            completed_endpoints += 1
            max_extension_used_px = max(max_extension_used_px, distance)
        extended.append(_deduplicate_segment_coords(np.vstack(parts)).astype(np.float32))

    updated = dict(result)
    updated["shorelines"] = extended
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = {
        "applied": completed_endpoints > 0,
        "completed_endpoints": int(completed_endpoints),
        "max_extension_px": float(max_extension_px),
        "max_extension_used_px": float(max_extension_used_px),
        "boundary_tolerance_px": float(boundary_tolerance_px),
        "tangent_window": int(tangent_window),
        "interpolation": "endpoint tangent extrapolated to the first image-boundary intersection",
    }
    postprocess["final_output_segments"] = len(extended)
    updated["postprocess"] = postprocess
    return updated


def _true_runs(mask):
    mask = np.asarray(mask, dtype=bool)
    if mask.size == 0:
        return []
    edges = np.where(np.diff(np.r_[0, mask.astype(np.int8), 0]) != 0)[0].reshape(-1, 2)
    return [(int(start), int(end)) for start, end in edges]


def _unit_vector(vector):
    vector = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    if norm < 1e-6:
        return None
    return vector / norm


def _interpolate_cloud_run(coords, start, end, tangent_window=32, tension=0.35):
    coords = np.asarray(coords, dtype=np.float32)
    if start <= 0 or end >= coords.shape[0] or end <= start:
        return None

    left_idx = start - 1
    right_idx = end
    p0 = coords[left_idx]
    p1 = coords[right_idx]
    span = float(np.linalg.norm(p1 - p0))
    if span < 1e-6:
        return None

    left_ref = max(0, left_idx - int(tangent_window))
    right_ref = min(coords.shape[0] - 1, right_idx + int(tangent_window))
    tangent0 = _unit_vector(coords[left_idx] - coords[left_ref])
    tangent1 = _unit_vector(coords[right_ref] - coords[right_idx])
    if tangent0 is None or tangent1 is None:
        tangent0 = _unit_vector(p1 - p0)
        tangent1 = tangent0
    if tangent0 is None or tangent1 is None:
        return None

    m0 = tangent0 * span * float(tension)
    m1 = tangent1 * span * float(tension)
    count = end - start
    values = []
    for idx in range(count):
        u = float(idx + 1) / float(count + 1)
        h00 = 2.0 * u**3 - 3.0 * u**2 + 1.0
        h10 = u**3 - 2.0 * u**2 + u
        h01 = -2.0 * u**3 + 3.0 * u**2
        h11 = u**3 - u**2
        hermite = h00 * p0 + h10 * m0 + h01 * p1 + h11 * m1
        linear = p0 * (1.0 - u) + p1 * u
        values.append((0.65 * hermite + 0.35 * linear).astype(np.float32))
    return np.asarray(values, dtype=np.float32)


def _regularize_cloud_near_closed_loops(
    result,
    scene_inputs,
    *,
    cloud_buffer_px=12,
    max_chord_px=25.0,
    min_path_length_px=80.0,
    min_path_to_chord_ratio=8.0,
    min_lateral_excursion_px=20.0,
    max_loop_points=120,
    min_cloud_ratio=0.15,
    interpolation_max_points=24,
    simplify_tolerance_px=0.8,
    smoothing_sigma=0.8,
):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return result

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    regularized = []
    regularized_loops = 0
    max_loop_path_length_px = 0.0
    max_path_to_chord_ratio = 0.0

    def _candidate_loops(coords):
        if coords.shape[0] < 14:
            return []
        step_lengths = np.linalg.norm(np.diff(coords, axis=0), axis=1)
        cumulative = np.r_[0.0, np.cumsum(step_lengths)]
        candidates = []
        for start in range(0, coords.shape[0] - 12):
            stop_limit = min(coords.shape[0] - 1, start + int(max_loop_points))
            for stop in range(start + 12, stop_limit + 1):
                chord = float(np.linalg.norm(coords[stop] - coords[start]))
                if chord < 1e-6 or chord > float(max_chord_px):
                    continue
                path_length = float(cumulative[stop] - cumulative[start])
                if path_length < float(min_path_length_px):
                    continue
                path_to_chord_ratio = path_length / chord
                if path_to_chord_ratio < float(min_path_to_chord_ratio):
                    continue

                vector = coords[stop] - coords[start]
                vector_norm = float(np.linalg.norm(vector))
                if vector_norm < 1e-6:
                    continue
                subpath = coords[start : stop + 1]
                relative = subpath - coords[start]
                lateral = np.abs(vector[0] * relative[:, 1] - vector[1] * relative[:, 0]) / vector_norm
                lateral_excursion = float(np.max(lateral))
                if lateral_excursion < float(min_lateral_excursion_px):
                    continue

                cloud_ratio = _sample_mask_ratio_along_coords(cloud_influence, subpath)
                if cloud_ratio < float(min_cloud_ratio):
                    continue
                candidates.append(
                    {
                        "start": int(start),
                        "stop": int(stop),
                        "path_length": path_length,
                        "path_to_chord_ratio": path_to_chord_ratio,
                        "lateral_excursion": lateral_excursion,
                        "chord": chord,
                        "cloud_ratio": float(cloud_ratio),
                    }
                )
        return candidates

    def _choose_non_overlapping(candidates):
        selected = []
        for candidate in sorted(
            candidates,
            key=lambda item: (item["path_length"], item["path_to_chord_ratio"]),
            reverse=True,
        ):
            if any(
                not (
                    candidate["stop"] < chosen["start"]
                    or candidate["start"] > chosen["stop"]
                )
                for chosen in selected
            ):
                continue
            selected.append(candidate)
        selected.sort(key=lambda item: item["start"])
        return selected

    def _replace_loops(coords, loops):
        parts = []
        cursor = 0
        for loop in loops:
            start = loop["start"]
            stop = loop["stop"]
            parts.append(coords[cursor : start + 1])
            interpolation_count = max(
                2,
                min(int(interpolation_max_points), int(np.ceil(loop["chord"]))),
            )
            weights = np.linspace(
                0.0,
                1.0,
                interpolation_count + 2,
                dtype=np.float32,
            )[1:-1, None]
            interpolated = coords[start] * (1.0 - weights) + coords[stop] * weights
            parts.append(interpolated.astype(np.float32))
            cursor = stop
        parts.append(coords[cursor:])
        return _deduplicate_segment_coords(np.vstack(parts))

    for segment in result.get("shorelines", []):
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        loops = _choose_non_overlapping(_candidate_loops(coords))
        if loops:
            coords = _replace_loops(coords, loops)
            if coords.shape[0] >= 3:
                coords = simplify_segment_coords(coords, tolerance_px=simplify_tolerance_px)
                coords = smooth_segment_coords(
                    coords,
                    sigma=smoothing_sigma,
                    preserve_endpoints=True,
                )
                coords = _deduplicate_segment_coords(coords)
            regularized_loops += len(loops)
            max_loop_path_length_px = max(
                max_loop_path_length_px,
                max(loop["path_length"] for loop in loops),
            )
            max_path_to_chord_ratio = max(
                max_path_to_chord_ratio,
                max(loop["path_to_chord_ratio"] for loop in loops),
            )

        if coords.shape[0] >= 2:
            regularized.append(coords.astype(np.float32))

    metadata = {
        "applied": regularized_loops > 0,
        "reason": None,
        "input_segments": len(result.get("shorelines", [])),
        "output_segments": len(regularized),
        "regularized_loops": int(regularized_loops),
        "cloud_buffer_px": int(cloud_buffer_px),
        "max_chord_px": float(max_chord_px),
        "min_path_length_px": float(min_path_length_px),
        "min_path_to_chord_ratio": float(min_path_to_chord_ratio),
        "min_lateral_excursion_px": float(min_lateral_excursion_px),
        "max_loop_points": int(max_loop_points),
        "min_cloud_ratio": float(min_cloud_ratio),
        "max_loop_path_length_px": float(max_loop_path_length_px),
        "max_path_to_chord_ratio": float(max_path_to_chord_ratio),
        "interpolation": "near-closed cloud loop replaced with local linear interpolation",
    }
    if not metadata["applied"]:
        metadata["reason"] = "No near-closed cloud-influenced shoreline loops were detected."

    updated = dict(result)
    updated["shorelines"] = regularized
    postprocess = dict(updated.get("postprocess") or {})
    postprocess["cloud_loop_regularization"] = metadata
    postprocess["final_output_segments"] = len(regularized)
    updated["postprocess"] = postprocess
    return updated


def _regularize_cloud_reference_detours(
    result,
    scene_inputs,
    reference_result,
    *,
    cloud_buffer_px=25,
    min_run_points=3,
    max_endpoint_distance_px=40.0,
    min_path_length_ratio=1.00,
    min_mean_reference_distance_px=3.0,
    strong_reference_divergence_px=8.0,
    max_reference_path_length_px=900.0,
    max_reference_tail_length_px=120.0,
    boundary_tolerance_px=3.0,
    short_spike_max_points=12,
    short_spike_min_peak_distance_px=6.0,
    short_spike_min_mean_distance_px=4.0,
    short_spike_max_reference_to_path_ratio=4.0,
    simplify_tolerance_px=0.8,
    smoothing_sigma=0.6,
):
    if reference_result is None:
        return result

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return result

    reference_lines = []
    for segment in reference_result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue
        line = LineString(coords)
        if line.length > 0:
            reference_lines.append(line)
    if not reference_lines:
        return result

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    corrected = []
    corrected_detours = 0
    corrected_short_spikes = 0
    completed_reference_tails = 0
    max_path_length_ratio = 0.0
    max_reference_distance_px = 0.0
    max_mean_reference_distance_px = 0.0

    def _reference_candidate(coords, start, end):
        current_path = coords[start:end]
        if current_path.shape[0] < int(min_run_points):
            return None
        current_line = LineString(current_path)
        current_length = float(current_line.length)
        if current_length <= 0:
            return None

        start_point = Point(coords[start])
        end_point = Point(coords[end - 1])
        best = None
        for line in reference_lines:
            start_distance = float(line.distance(start_point))
            end_distance = float(line.distance(end_point))
            if (
                start_distance > float(max_endpoint_distance_px)
                or end_distance > float(max_endpoint_distance_px)
            ):
                continue

            start_measure = line.project(start_point)
            end_measure = line.project(end_point)
            reference_length = abs(float(end_measure - start_measure))
            if reference_length <= 0 or reference_length > float(max_reference_path_length_px):
                continue

            path_length_ratio = current_length / max(reference_length, 1e-6)
            point_distances = np.asarray(
                [line.distance(Point(point)) for point in current_path],
                dtype=np.float32,
            )
            mean_reference_distance = float(np.mean(point_distances))
            if mean_reference_distance < float(min_mean_reference_distance_px):
                continue
            max_reference_distance = float(np.max(point_distances))

            accepted_as_short_spike = False
            if path_length_ratio < float(min_path_length_ratio):
                reference_to_path_ratio = reference_length / max(current_length, 1e-6)
                accepted_as_short_spike = bool(
                    current_path.shape[0] <= int(short_spike_max_points)
                    and max_reference_distance >= float(short_spike_min_peak_distance_px)
                    and mean_reference_distance >= float(short_spike_min_mean_distance_px)
                    and reference_to_path_ratio <= float(short_spike_max_reference_to_path_ratio)
                )
                if not accepted_as_short_spike:
                    continue

            reference_geom = substring(line, start_measure, end_measure)
            if reference_geom.geom_type != "LineString" or len(reference_geom.coords) < 2:
                continue
            reference_path = np.asarray(reference_geom.coords, dtype=np.float32)
            if np.linalg.norm(reference_path[0] - coords[start]) > np.linalg.norm(
                reference_path[-1] - coords[start]
            ):
                reference_path = reference_path[::-1].copy()

            score = (
                -path_length_ratio,
                -mean_reference_distance,
                start_distance + end_distance,
            )
            candidate = {
                "score": score,
                "start": int(start),
                "end": int(end),
                "reference_path": reference_path,
                "path_length_ratio": float(path_length_ratio),
                "accepted_as_short_spike": bool(accepted_as_short_spike),
                "max_reference_distance_px": max_reference_distance,
                "mean_reference_distance_px": mean_reference_distance,
            }
            if best is None or score < best["score"]:
                best = candidate
        return best

    def _select_detours(coords):
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        reference_distances = np.asarray(
            [
                min(line.distance(Point(point)) for line in reference_lines)
                for point in coords
            ],
            dtype=np.float32,
        )
        divergent = (
            (
                cloud_influence[rows, cols]
                & (reference_distances >= float(min_mean_reference_distance_px))
            )
            | (reference_distances >= float(strong_reference_divergence_px))
        )
        candidates = []
        for start, end in _true_runs(divergent):
            while start > 0 and reference_distances[start - 1] > 1.0:
                start -= 1
            while end < coords.shape[0] and reference_distances[end] > 1.0:
                end += 1
            start = max(0, start - 1)
            end = min(coords.shape[0], end + 1)
            candidate = _reference_candidate(coords, start, end)
            if candidate is not None:
                candidates.append(candidate)

        selected = []
        for candidate in sorted(
            candidates,
            key=lambda item: (
                item["path_length_ratio"],
                item["mean_reference_distance_px"],
            ),
            reverse=True,
        ):
            if any(
                not (
                    candidate["end"] <= chosen["start"]
                    or candidate["start"] >= chosen["end"]
                )
                for chosen in selected
            ):
                continue
            selected.append(candidate)
        selected.sort(key=lambda item: item["start"])
        return selected

    def _replace_detours(coords, detours):
        parts = []
        cursor = 0
        for detour in detours:
            start = detour["start"]
            end = detour["end"]
            replacement = _deduplicate_segment_coords(
                np.vstack(
                    [
                        coords[start],
                        detour["reference_path"],
                        coords[end - 1],
                    ]
                )
            )
            parts.append(coords[cursor:start])
            parts.append(replacement)
            cursor = end
        parts.append(coords[cursor:])
        return _deduplicate_segment_coords(np.vstack([part for part in parts if len(part)]))

    def _near_image_boundary(point):
        x, y = np.asarray(point, dtype=np.float32)
        height, width = cloud_influence.shape
        tolerance = float(boundary_tolerance_px)
        return bool(
            x <= tolerance
            or y <= tolerance
            or x >= (width - 1 - tolerance)
            or y >= (height - 1 - tolerance)
        )

    def _reference_tail(endpoint, outward_direction):
        endpoint_point = Point(endpoint)
        outward_direction = _unit_vector(outward_direction)
        if outward_direction is None:
            return None
        best = None
        for line in reference_lines:
            endpoint_distance = float(line.distance(endpoint_point))
            if endpoint_distance > float(max_endpoint_distance_px):
                continue
            measure = float(line.project(endpoint_point))
            for reference_end_measure in (0.0, float(line.length)):
                tail_length = abs(reference_end_measure - measure)
                if tail_length <= 1e-6 or tail_length > float(max_reference_tail_length_px):
                    continue
                reference_end = np.asarray(
                    line.interpolate(reference_end_measure).coords[0],
                    dtype=np.float32,
                )
                if not _near_image_boundary(reference_end):
                    continue
                tail_geom = substring(line, measure, reference_end_measure)
                if tail_geom.geom_type != "LineString" or len(tail_geom.coords) < 2:
                    continue
                tail = np.asarray(tail_geom.coords, dtype=np.float32)
                if np.linalg.norm(tail[0] - endpoint) > np.linalg.norm(tail[-1] - endpoint):
                    tail = tail[::-1].copy()
                extension_direction = _unit_vector(tail[-1] - endpoint)
                if extension_direction is None or float(np.dot(extension_direction, outward_direction)) <= 0.0:
                    continue
                score = (endpoint_distance, tail_length)
                if best is None or score < best["score"]:
                    best = {"score": score, "coords": tail}
        return None if best is None else best["coords"]

    def _complete_boundary_tails(coords):
        nonlocal completed_reference_tails
        if coords.shape[0] < 2:
            return coords
        start_tail = _reference_tail(coords[0], coords[0] - coords[1])
        end_tail = _reference_tail(coords[-1], coords[-1] - coords[-2])
        parts = []
        if start_tail is not None:
            parts.append(start_tail[::-1])
            completed_reference_tails += 1
        parts.append(coords)
        if end_tail is not None:
            parts.append(end_tail)
            completed_reference_tails += 1
        if len(parts) == 1:
            return coords
        return _deduplicate_segment_coords(np.vstack(parts))

    for segment in result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        detours = _select_detours(coords)
        if detours:
            coords = _replace_detours(coords, detours)
            if coords.shape[0] >= 3:
                coords = simplify_segment_coords(coords, tolerance_px=simplify_tolerance_px)
                coords = smooth_segment_coords(
                    coords,
                    sigma=smoothing_sigma,
                    preserve_endpoints=True,
                )
                coords = _deduplicate_segment_coords(coords)
            corrected_detours += len(detours)
            corrected_short_spikes += int(
                sum(1 for detour in detours if detour.get("accepted_as_short_spike", False))
            )
            max_path_length_ratio = max(
                max_path_length_ratio,
                max(detour["path_length_ratio"] for detour in detours),
            )
            max_reference_distance_px = max(
                max_reference_distance_px,
                max(detour.get("max_reference_distance_px", 0.0) for detour in detours),
            )
            max_mean_reference_distance_px = max(
                max_mean_reference_distance_px,
                max(detour["mean_reference_distance_px"] for detour in detours),
            )
        coords = _complete_boundary_tails(coords)
        if coords.shape[0] >= 2:
            corrected.append(coords.astype(np.float32))

    metadata = {
        "applied": corrected_detours > 0 or completed_reference_tails > 0,
        "reason": None,
        "input_segments": len(result.get("shorelines", [])),
        "output_segments": len(corrected),
        "corrected_detours": int(corrected_detours),
        "corrected_short_spikes": int(corrected_short_spikes),
        "completed_reference_tails": int(completed_reference_tails),
        "cloud_buffer_px": int(cloud_buffer_px),
        "min_run_points": int(min_run_points),
        "max_endpoint_distance_px": float(max_endpoint_distance_px),
        "min_path_length_ratio": float(min_path_length_ratio),
        "min_mean_reference_distance_px": float(min_mean_reference_distance_px),
        "strong_reference_divergence_px": float(strong_reference_divergence_px),
        "max_reference_path_length_px": float(max_reference_path_length_px),
        "max_reference_tail_length_px": float(max_reference_tail_length_px),
        "boundary_tolerance_px": float(boundary_tolerance_px),
        "short_spike_max_points": int(short_spike_max_points),
        "short_spike_min_peak_distance_px": float(short_spike_min_peak_distance_px),
        "short_spike_min_mean_distance_px": float(short_spike_min_mean_distance_px),
        "short_spike_max_reference_to_path_ratio": float(short_spike_max_reference_to_path_ratio),
        "max_path_length_ratio": float(max_path_length_ratio),
        "max_reference_distance_px": float(max_reference_distance_px),
        "max_mean_reference_distance_px": float(max_mean_reference_distance_px),
        "reference_method": reference_result.get("method"),
        "interpolation": (
            "cloud-influenced detour replaced by temporal reference guide substring; "
            "short missing tails may be completed to the image boundary"
        ),
    }
    if not metadata["applied"]:
        metadata["reason"] = (
            "No cloud-influenced detour or missing boundary tail was sufficiently "
            "supported by the temporal reference guide."
        )

    updated = dict(result)
    updated["shorelines"] = corrected
    postprocess = dict(updated.get("postprocess") or {})
    postprocess["cloud_reference_detour_regularization"] = metadata
    postprocess["final_output_segments"] = len(corrected)
    updated["postprocess"] = postprocess
    return updated


def _regularize_cloud_backfilled_shorelines(
    result,
    scene_inputs,
    *,
    cloud_buffer_px=5,
    min_run_points=8,
    max_interpolation_run_points=320,
    simplify_tolerance_px=1.5,
    smoothing_sigma=3.0,
):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return result

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    cleaned = []
    cleaned_runs = 0
    skipped_edge_runs = 0
    skipped_long_runs = 0
    max_cleaned_run_points = 0

    for segment in result.get("shorelines", []):
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        cloud_vertices = cloud_influence[rows, cols]
        updated = coords.copy()

        for start, end in _true_runs(cloud_vertices):
            run_points = end - start
            if run_points < int(min_run_points):
                continue
            if run_points > int(max_interpolation_run_points):
                skipped_long_runs += 1
                continue
            interpolated = _interpolate_cloud_run(updated, start, end)
            if interpolated is None:
                skipped_edge_runs += 1
                continue
            updated[start:end] = interpolated
            cleaned_runs += 1
            max_cleaned_run_points = max(max_cleaned_run_points, run_points)

        if updated.shape[0] >= 3:
            updated = simplify_segment_coords(updated, tolerance_px=simplify_tolerance_px)
            updated = smooth_segment_coords(updated, sigma=smoothing_sigma, preserve_endpoints=True)
            updated = _deduplicate_segment_coords(updated)
        if updated.shape[0] >= 2:
            cleaned.append(updated.astype(np.float32))

    cleaned.sort(key=lambda item: len(item), reverse=True)
    metadata = {
        "applied": cleaned_runs > 0,
        "reason": None,
        "input_segments": len(result.get("shorelines", [])),
        "output_segments": len(cleaned),
        "cleaned_runs": int(cleaned_runs),
        "skipped_edge_runs": int(skipped_edge_runs),
        "skipped_long_runs": int(skipped_long_runs),
        "max_cleaned_run_points": int(max_cleaned_run_points),
        "cloud_buffer_px": int(cloud_buffer_px),
        "min_run_points": int(min_run_points),
        "max_interpolation_run_points": int(max_interpolation_run_points),
        "interpolation": "clear-anchor Hermite interpolation over cloud-influenced runs",
        "simplify_tolerance_px": float(simplify_tolerance_px),
        "smoothing_sigma": float(smoothing_sigma),
    }
    if not metadata["applied"]:
        metadata["reason"] = "No interior cloud-influenced shoreline runs were available for cleanup."

    updated_result = dict(result)
    updated_result["shorelines"] = cleaned
    postprocess = dict(updated_result.get("postprocess") or {})
    postprocess["cloud_morphology_cleanup"] = metadata
    postprocess["final_output_segments"] = len(cleaned)
    updated_result["postprocess"] = postprocess
    return updated_result


def _regularize_high_elevation_temporal_shoreline(
    result,
    scene_inputs,
    *,
    max_elevation_m=25.0,
    max_snap_distance_px=120.0,
    smoothing_sigma=3.0,
):
    dem_data = scene_inputs.get("dem_data")
    if dem_data is None:
        return result

    dem_data = np.asarray(dem_data, dtype=np.float32)
    low_elevation_mask = np.isfinite(dem_data) & (dem_data <= float(max_elevation_m))
    if not np.any(low_elevation_mask):
        return result

    distance_to_low, nearest_low_indices = distance_transform_edt(
        ~low_elevation_mask,
        return_indices=True,
    )
    corrected = []
    snapped_points = 0
    skipped_far_points = 0
    high_points_before = 0
    high_points_after = 0

    def _snap_high_vertices(coords):
        snapped = 0
        skipped = 0
        elevations = _sample_array_at_coords(dem_data, coords)
        high_mask = np.isfinite(elevations) & (elevations > float(max_elevation_m))
        if not np.any(high_mask):
            return coords, snapped, skipped

        updated_coords = coords.copy()
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, dem_data.shape[1] - 1)
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, dem_data.shape[0] - 1)
        for idx in np.flatnonzero(high_mask):
            row = rows[idx]
            col = cols[idx]
            snap_distance = float(distance_to_low[row, col])
            if snap_distance > float(max_snap_distance_px):
                skipped += 1
                continue
            nearest_row = int(nearest_low_indices[0, row, col])
            nearest_col = int(nearest_low_indices[1, row, col])
            updated_coords[idx] = np.array([nearest_col, nearest_row], dtype=np.float32)
            snapped += 1
        return updated_coords, snapped, skipped

    for segment in result.get("shorelines", []):
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim != 2 or coords.shape[0] < 2:
            continue

        elevations = _sample_array_at_coords(dem_data, coords)
        high_mask = np.isfinite(elevations) & (elevations > float(max_elevation_m))
        high_points_before += int(np.count_nonzero(high_mask))
        updated = coords.copy()

        updated, snapped, skipped = _snap_high_vertices(updated)
        snapped_points += snapped
        skipped_far_points += skipped

        if updated.shape[0] >= 3:
            updated = smooth_segment_coords(updated, sigma=smoothing_sigma, preserve_endpoints=True)
            updated = _deduplicate_segment_coords(updated)
            updated, snapped, skipped = _snap_high_vertices(updated)
            snapped_points += snapped
            skipped_far_points += skipped

        updated_elevations = _sample_array_at_coords(dem_data, updated)
        high_points_after += int(
            np.count_nonzero(np.isfinite(updated_elevations) & (updated_elevations > float(max_elevation_m)))
        )
        corrected.append(updated.astype(np.float32))

    corrected.sort(key=lambda item: len(item), reverse=True)
    metadata = {
        "applied": snapped_points > 0,
        "reason": None,
        "input_segments": len(result.get("shorelines", [])),
        "output_segments": len(corrected),
        "snapped_points": int(snapped_points),
        "skipped_far_points": int(skipped_far_points),
        "max_elevation_m": float(max_elevation_m),
        "max_snap_distance_px": float(max_snap_distance_px),
        "high_points_before": int(high_points_before),
        "high_points_after": int(high_points_after),
        "smoothing_sigma": float(smoothing_sigma),
    }
    if not metadata["applied"]:
        metadata["reason"] = "No high-elevation temporal shoreline vertices were close enough to coastal DEM support."

    updated_result = dict(result)
    updated_result["shorelines"] = corrected
    postprocess = dict(updated_result.get("postprocess") or {})
    postprocess["coastal_dem_regularization"] = metadata
    postprocess["final_output_segments"] = len(corrected)
    updated_result["postprocess"] = postprocess
    return updated_result


def _preserve_observed_clear_shorelines(
    results,
    scene_inputs,
    *,
    target_method="awei_reconstructed",
    baseline_method="awei",
    metadata_key="observed_clear_preservation",
    missing_distance_px=25.0,
    min_points=24,
    openness_radius_px=70,
    min_mean_water_fraction=0.38,
):
    target = results.get(target_method)
    baseline = results.get(baseline_method)
    if target is None or baseline is None:
        return results

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return results

    target_shorelines = target.get("shorelines", [])
    baseline_shorelines = baseline.get("shorelines", [])
    metadata = {
        "applied": False,
        "reason": None,
        "target_method": target_method,
        "baseline_method": baseline_method,
        "target_input_segments": len(target_shorelines),
        "baseline_segments": len(baseline_shorelines),
        "preserved_segments": 0,
        "dropped_low_openness_segments": 0,
        "output_segments": len(target_shorelines),
        "missing_distance_px": float(missing_distance_px),
        "openness_radius_px": int(openness_radius_px),
        "min_mean_water_fraction": float(min_mean_water_fraction),
    }
    if not baseline_shorelines:
        metadata["reason"] = "No observed baseline shoreline segments available."
        updated = dict(target)
        postprocess = dict(updated.get("postprocess") or {})
        postprocess[metadata_key] = metadata
        updated["postprocess"] = postprocess
        results = dict(results)
        results[target_method] = updated
        return results

    target_mask = _rasterize_shoreline_vertices(target_shorelines, clear_mask.shape)
    if np.any(target_mask):
        distance_to_target = distance_transform_edt(~target_mask)
    else:
        distance_to_target = np.full(clear_mask.shape, np.inf, dtype=np.float32)

    missing_clear_mask = clear_mask & (distance_to_target >= float(missing_distance_px))
    preserved = _split_reference_segments_by_mask(
        baseline_shorelines,
        missing_clear_mask,
        min_points=min_points,
    )
    baseline_water_mask = np.asarray(
        baseline.get("display_field", scene_inputs.get("water_score", np.zeros_like(clear_mask))),
        dtype=np.float32,
    ) >= 0.5
    preserved, dropped_low_openness = _filter_segments_by_local_water_openness(
        preserved,
        baseline_water_mask,
        radius_px=openness_radius_px,
        min_mean_water_fraction=min_mean_water_fraction,
    )
    if not preserved:
        metadata["reason"] = "Observed clear shoreline was already represented or failed coastal openness filtering."
        metadata["dropped_low_openness_segments"] = int(dropped_low_openness)
        updated = dict(target)
        postprocess = dict(updated.get("postprocess") or {})
        postprocess[metadata_key] = metadata
        updated["postprocess"] = postprocess
        results = dict(results)
        results[target_method] = updated
        return results

    merged_shorelines = list(target_shorelines) + preserved
    merged_shorelines.sort(key=lambda item: len(item), reverse=True)

    metadata["applied"] = True
    metadata["preserved_segments"] = len(preserved)
    metadata["dropped_low_openness_segments"] = int(dropped_low_openness)
    metadata["output_segments"] = len(merged_shorelines)

    updated = dict(target)
    updated["shorelines"] = merged_shorelines
    title = updated.get("title", target_method)
    suffix = " + Observed clear shoreline preserved"
    if suffix not in title:
        updated["title"] = f"{title}{suffix}"
    postprocess = dict(updated.get("postprocess") or {})
    postprocess[metadata_key] = metadata
    postprocess["final_output_segments"] = len(merged_shorelines)
    updated["postprocess"] = postprocess

    results = dict(results)
    results[target_method] = updated
    return results


def run_method_suite(
    scene_inputs,
    upsample=DEFAULT_UPSAMPLE,
    enable_reconstruction=False,
    safe_path=None,
    dem_path=None,
    reconstruction_config=None,
    datum_correction_config=None,
    shoreline_refinement_config=None,
    temporal_reference_result=None,
    temporal_reference_metadata=None,
    max_reference_tide_delta_m=1.0,
):
    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    scene_inputs = {**scene_inputs, "datum_correction_config": datum_config}
    awei_result = run_awei_water_detection(scene_inputs, upsample=upsample)
    temporal_awei_result = None
    results = {
        awei_result["method"]: awei_result,
    }

    timestamp = None
    location = None
    tide_info = None
    needs_target_tide = bool(
        datum_config.get("enabled", False)
        or (
            temporal_reference_result is not None
            and datum_config.get("reference_tide_normalization_enabled", True)
        )
    )
    if needs_target_tide:
        if safe_path is None:
            raise ValueError(
                "safe_path is required when tidal datum correction or reference tide normalization is enabled"
            )
        timestamp = infer_scene_timestamp(safe_path)
        location = infer_scene_location(scene_inputs["profile"])
        tide_info = validate_tide_data(
            timestamp,
            location,
            method=datum_config.get("tide_method", "pyTMD"),
        )
        if temporal_reference_metadata is not None:
            temporal_reference_metadata = {
                **temporal_reference_metadata,
                "target_tide_level_m": float(tide_info.get("tide_level", 0.0)),
                "target_tide_valid": bool(tide_info.get("valid", False)),
                "target_tide_method": datum_config.get("tide_method", "pyTMD"),
                "target_tide_warning": tide_info.get("warning"),
                "target_tide_source": tide_info.get("source"),
                "target_tide_source_quality": tide_info.get("source_quality"),
                "target_tide_reference_datum": tide_info.get("reference_datum"),
                "target_tide_fallback_used": bool(tide_info.get("fallback_used", False)),
                "target_tide_source_detail": tide_info.get("source_detail"),
                "target_tide_model_grid_latitude": tide_info.get("model_grid_latitude"),
                "target_tide_model_grid_longitude": tide_info.get("model_grid_longitude"),
                "target_wave_height_m": tide_info.get("wave_height_m"),
                "target_wave_period_s": tide_info.get("wave_period_s"),
                "target_wave_direction_deg": tide_info.get("wave_direction_deg"),
                "target_wind_wave_height_m": tide_info.get("wind_wave_height_m"),
                "target_swell_wave_height_m": tide_info.get("swell_wave_height_m"),
                "target_ocean_current_velocity_kmh": tide_info.get("ocean_current_velocity_kmh"),
                "target_sea_state_quality": tide_info.get("sea_state_quality"),
                "target_sea_state_warning": tide_info.get("sea_state_warning"),
            }

    temporal_awei_result = _build_temporal_water_score_candidate(
        scene_inputs,
        awei_result,
        temporal_reference_result,
        temporal_reference_metadata=temporal_reference_metadata,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    if temporal_awei_result is not None:
        results[temporal_awei_result["method"]] = temporal_awei_result

    if enable_reconstruction:
        if safe_path is None:
            raise ValueError("safe_path is required when enable_reconstruction=True")

        reconstruction_config = reconstruction_config or {}
        use_temporal_morphology = bool(
            reconstruction_config.get("use_temporal_morphology_reconstruction", False)
        )
        if use_temporal_morphology and temporal_awei_result is not None:
            reconstruction_result = _build_temporal_morphology_reconstruction_candidate(
                temporal_awei_result
            )
            results[reconstruction_result["method"]] = reconstruction_result
        else:
            has_clouds = not np.all(np.asarray(scene_inputs.get("clear_mask"), dtype=bool))
            if timestamp is None:
                timestamp = infer_scene_timestamp(safe_path)
            if location is None:
                location = infer_scene_location(scene_inputs["profile"])
            resolved_dem_path = dem_path or scene_inputs.get("dem_path")
            needs_dem = float(reconstruction_config.get("dem_weight", 0.3)) > 0.0
            water_mask = np.asarray(scene_inputs["water_score"], dtype=np.float32) >= 0.5
            gap_info = detect_shoreline_gap_regions(
                water_mask=water_mask,
                clear_mask=scene_inputs["clear_mask"],
            )
            has_shoreline_gaps = bool(np.any(gap_info.get("gap_mask", False)))
            if resolved_dem_path is None and has_clouds and has_shoreline_gaps and needs_dem:
                resolved_dem_path = fetch_copernicus_dem_for_profile(
                    scene_inputs["profile"],
                    cache_key=f"{infer_scene_id(safe_path)}_{scene_inputs['profile']['width']}x{scene_inputs['profile']['height']}",
                )
            reconstruction_result = run_reconstructed_water_detection(
                scene_inputs=scene_inputs,
                timestamp=timestamp,
                location=location,
                dem_path=str(resolved_dem_path) if resolved_dem_path is not None else None,
                reconstruction_config=reconstruction_config,
                shoreline_config={"level": 0.5, "upsample": upsample},
                fallback_result=awei_result,
                source_field=awei_result.get("display_field", scene_inputs["water_score"]),
                method_name="awei_reconstructed",
                display_label="Reconstructed AWEI_sh Water Score Map",
                title_prefix="Reconstructed AWEI_sh Water-Index Workflow",
            )
            results[reconstruction_result["method"]] = reconstruction_result
            results = _apply_temporal_reference_guide(
                results,
                scene_inputs,
                temporal_reference_result,
                reference_metadata=temporal_reference_metadata,
                datum_correction_config=datum_config,
                max_reference_tide_delta_m=max_reference_tide_delta_m,
            )

    if datum_config.get("enabled", False):
        for method_name in list(results.keys()):
            results[method_name] = _apply_tidal_datum_correction_to_result(
                results[method_name],
                scene_inputs=scene_inputs,
                tide_info=tide_info,
                datum_correction_config=datum_config,
            )

    refinement_config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    if refinement_config.get("enabled", False):
        for method_name in list(results.keys()):
            results[method_name] = _apply_shoreline_refinement_to_result(
                results[method_name],
                scene_inputs=scene_inputs,
                shoreline_refinement_config=refinement_config,
            )
        if "awei_temporal" in results:
            results["awei_temporal"] = _regularize_cloud_artifacts_with_clear_guard(
                results["awei_temporal"],
                scene_inputs,
                temporal_reference_result,
                shoreline_refinement_config=refinement_config,
            )
            temporal_cleanup_candidate = _regularize_cloud_backfilled_shorelines(
                results["awei_temporal"],
                scene_inputs,
                cloud_buffer_px=6,
                min_run_points=5,
                max_interpolation_run_points=160,
                simplify_tolerance_px=0.9,
                smoothing_sigma=1.8,
            )
            results["awei_temporal"] = _accept_candidate_by_reference_shape(
                results["awei_temporal"],
                temporal_cleanup_candidate,
                scene_inputs,
                temporal_reference_result,
                cloud_buffer_px=8,
                max_mae_increase_px=0.35,
            )
        if "awei_reconstructed" in results:
            fast_morphology_reconstruction = (
                results["awei_reconstructed"].get("reconstruction_mode")
                == "temporal_morphology"
            )
            if fast_morphology_reconstruction:
                results["awei_reconstructed"] = _regularize_high_elevation_temporal_shoreline(
                    results["awei_reconstructed"],
                    scene_inputs,
                )
            else:
                results = _apply_temporal_reference_guide(
                    results,
                    scene_inputs,
                    temporal_reference_result,
                    reference_metadata=temporal_reference_metadata,
                    datum_correction_config=datum_config,
                    max_reference_tide_delta_m=max_reference_tide_delta_m,
                )
                results = _preserve_observed_clear_shorelines(results, scene_inputs)
                results = _apply_temporal_reference_guide(
                    results,
                    scene_inputs,
                    temporal_reference_result,
                    reference_metadata=temporal_reference_metadata,
                    datum_correction_config=datum_config,
                    metadata_key="post_preservation_temporal_bridge",
                    max_reference_tide_delta_m=max_reference_tide_delta_m,
                    **DEFAULT_TEMPORAL_REFERENCE_CONFIG["post_preservation_guide"],
                )

    for method_name in list(results.keys()):
        results[method_name] = _apply_land_boundary_guard(
            results[method_name],
            scene_inputs,
            shoreline_refinement_config=refinement_config,
        )

    return results


def save_method_artifacts(scene_inputs, result, output_root, scene_id=None, file_stem=None):
    outputs = _method_output_paths(output_root, result["method"], scene_id=scene_id, file_stem=file_stem)
    output_rgb = scene_inputs.get("raw_rgb", scene_inputs["vis_rgb"])
    try:
        plot_water_detection_overview(
            output_rgb,
            output_rgb,
            result["shorelines"],
            water_score=result["display_field"],
            masks={"clear": scene_inputs["clear_mask"], "land": scene_inputs["land_mask"]},
            title="Shoreline overlay",
            save_path=outputs["overview"],
            water_score_label=result["display_label"],
            water_score_vmin=result["display_range"][0],
            water_score_vmax=result["display_range"][1],
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to save overview PNG {outputs['overview']}: {e}")

    try:
        export_simple_viewer(
            result["shorelines"],
            scene_inputs.get("raw_rgb", scene_inputs["vis_rgb"]),
            outputs["map_png"],
            extra_out_paths=[outputs["map_jpg"]],
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to save viewer PNGs: {e}")

    tidal_overlay_path = None
    tidal_metrics_path = None
    tidal_metadata = (result.get("postprocess") or {}).get("tidal_datum_correction") or {}
    reference_tide_metadata = (
        ((result.get("postprocess") or {}).get("temporal_reference_guide") or {}).get("reference_tide_normalization")
        or {}
    )
    before_tidal = result.get("tidal_datum_uncorrected_shorelines")
    if tidal_metadata.get("applied", False) and before_tidal:
        try:
            plot_tidal_correction_overlay(
                scene_inputs.get("raw_rgb", scene_inputs["vis_rgb"]),
                before_tidal,
                result.get("shorelines", []),
                outputs["tidal_correction_overlay"],
                tide_level_m=tidal_metadata.get("tide_level_m"),
                mean_shift_m=tidal_metadata.get("mean_abs_shift_m"),
                max_shift_m=tidal_metadata.get("max_abs_shift_m"),
            )
            tidal_overlay_path = str(outputs["tidal_correction_overlay"])
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Failed to save tidal correction overlay {outputs['tidal_correction_overlay']}: {e}")

    if tidal_metadata.get("applied", False):
        try:
            plot_tidal_correction_metrics(
                outputs["tidal_correction_metrics"],
                tide_metadata=tidal_metadata,
                reference_metadata=reference_tide_metadata,
            )
            tidal_metrics_path = str(outputs["tidal_correction_metrics"])
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Failed to save tidal correction metrics {outputs['tidal_correction_metrics']}: {e}")

    metadata_payload = {
        "method": result["method"],
        "artifact_stem": file_stem or result["method"],
        "display_label": result.get("display_label"),
        "title": result.get("title"),
        "water_index_name": result.get("water_index_name", scene_inputs.get("water_index_name")),
        "water_index_threshold": result.get(
            "water_index_threshold",
            scene_inputs.get("water_index_threshold"),
        ),
        "water_index_config": scene_inputs.get("water_index_config"),
        "water_index_stats": (
            _summarize_ndarray(scene_inputs["awei"])
            if scene_inputs.get("awei") is not None
            else None
        ),
        "reconstruction": result.get("reconstruction"),
        "reconstruction_applied": result.get("reconstruction_applied"),
        "reconstruction_mode": result.get("reconstruction_mode"),
        "reconstruction_report": result.get("reconstruction_report"),
        "reconstruction_fallback_reason": result.get("reconstruction_fallback_reason"),
        "reconstruction_segment_filtering": result.get("reconstruction_segment_filtering"),
        "reconstruction_gap_info": result.get("reconstruction_gap_info"),
        "postprocess": result.get("postprocess"),
        "scene_topography": {
            "dem_path": scene_inputs.get("dem_path"),
            "slope_penalty_applied": scene_inputs.get("slope_penalty_applied"),
            "slope_logit_config": scene_inputs.get("slope_logit_config"),
            "topography_warning": scene_inputs.get("topography_warning"),
        },
        "tidal_correction_overlay_png": tidal_overlay_path,
        "tidal_correction_metrics_png": tidal_metrics_path,
    }
    metadata_payload = _to_compact_jsonable(metadata_payload)
    _write_json(outputs["metadata"], metadata_payload)
    try:
        save_shoreline(
            result.get("shorelines", []),
            scene_inputs["profile"],
            outputs["vector_geojson"],
        )
        # Preserve the runtime decision trace alongside the final geometry.
        # The ordinary shoreline writer intentionally has no method-specific
        # properties, so provenance is emitted as a companion GeoJSON.
        postprocess = result.get("postprocess") or {}
        provenance = list(postprocess.get("segment_provenance") or [])
        if not provenance:
            # The temporal guide owns its trace under its metadata key. Keep
            # this lookup generic so future post-processing stages can expose
            # the same contract without duplicating geometry writers.
            for stage_metadata in postprocess.values():
                if isinstance(stage_metadata, dict) and stage_metadata.get("segment_provenance"):
                    provenance = list(stage_metadata["segment_provenance"])
                    break
        if not provenance:
            provenance = [
                {
                    "segment_id": f"segment_{index:03d}",
                    "source_class": "OBSERVED_TARGET_CANDIDATE",
                    "source_scene_role": "target",
                    "decision": "RETAINED_IN_TARGET_OUTPUT",
                    "provenance_status": "RUNTIME_TARGET_EXTRACTION_TRACE",
                }
                for index, _ in enumerate(result.get("shorelines", []) or [], start=1)
            ]
        features = []
        transform = scene_inputs["profile"]["transform"]
        crs = str(scene_inputs["profile"].get("crs"))
        for index, segment in enumerate(result.get("shorelines", []) or [], start=1):
            coords = np.asarray(segment, dtype=np.float32)
            if coords.ndim != 2 or coords.shape[0] < 2:
                continue
            world_coords = [list(transform * (float(x), float(y))) for x, y in coords]
            record = dict(provenance[index - 1]) if index <= len(provenance) else {
                "segment_id": f"segment_{index:03d}",
                "source_class": "RUNTIME_FINAL_SEGMENT_UNMAPPED",
                "source_scene_role": "unknown",
                "decision": "RETAINED_IN_FINAL_OUTPUT",
                "provenance_status": "RUNTIME_GEOMETRY_NOT_PRESENT_IN_PREVIOUS_STAGE_TRACE",
            }
            record.setdefault("segment_id", f"segment_{index:03d}")
            record["final_segment_index"] = index
            record.setdefault("provenance_status", "RUNTIME_DECISION_TRACE")
            features.append(
                {
                    "type": "Feature",
                    "properties": record,
                    "geometry": {"type": "LineString", "coordinates": world_coords},
                }
            )
        outputs["provenance_geojson"].parent.mkdir(parents=True, exist_ok=True)
        outputs["provenance_geojson"].write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": "shoreline_runtime_provenance",
                    "crs": {"type": "name", "properties": {"name": crs}},
                    "features": features,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning("Failed to save shoreline GeoJSON %s: %s", outputs["vector_geojson"], e)
    return outputs
