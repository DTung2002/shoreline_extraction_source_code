import argparse
import hashlib
import shutil
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from src.analysis.visualize import export_awei_map
from src.config.config import (
    DEFAULT_AOI_GEOJSON,
    DEFAULT_SHORELINE_REFINEMENT_CONFIG,
    DEFAULT_SLOPE_LOGIT_CONFIG,
    DEFAULT_TEMPORAL_REFERENCE_CONFIG,
    DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG,
)
from src.io.stac_search import (
    DEFAULT_STAC_API_URL,
    format_aoi_geojson_arg,
    get_band_asset_urls,
    get_stac_item_datetime,
    search_sentinel2_items,
    select_best_item,
)
from src.pipeline.demo_outputs import save_rgb_png, write_phase_dashboard
from src.pipeline.logging_utils import (
    configure_runtime_logging,
    log_method_results_summary,
    log_scene_summary,
)
from src.io.save_raster import save_scene_raster_artifacts
from src.reconstruction.tide import validate_tide_data
from src.water_detection import (
    infer_scene_location,
    run_method_suite,
    run_awei_water_detection,
    save_method_artifacts,
)
from src.water_detection.orchestrator import (
    _apply_temporal_reference_guide,
    _extend_shoreline_endpoints_to_image_boundary,
)
from src.water_detection.scene_loader import load_water_detection_scene_remote


OUTPUT_ROOT = Path("data/output")
POSTPROCESSING_ROOT = OUTPUT_ROOT / "postprocessing"
DEFAULT_LOG_FILE = POSTPROCESSING_ROOT / "logs" / "run_water_detection.log"
MEMORY_PROFILE_2_5GB_MB = 2560


def _coerce_positive_int(value, field_name):
    resolved = int(value)
    if resolved <= 0:
        raise ValueError(f"{field_name} must be a positive integer.")
    return resolved


def configure_memory_profile(memory_limit_mb, logger=None):
    if memory_limit_mb is None:
        return None

    budget_mb = _coerce_positive_int(memory_limit_mb, "memory_limit_mb")
    gdal_cache_mb = max(128, min(1024, budget_mb // 3))
    worker_threads = max(1, min(4, budget_mb // 640))

    os.environ["GDAL_CACHEMAX"] = str(gdal_cache_mb)
    for env_name in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[env_name] = str(worker_threads)

    profile = {
        "memory_limit_mb": budget_mb,
        "gdal_cache_mb": gdal_cache_mb,
        "worker_threads": worker_threads,
    }
    if logger is not None:
        logger.info(
            "Memory profile applied: target=%d MB | GDAL_CACHEMAX=%d MB | worker_threads=%d",
            budget_mb,
            gdal_cache_mb,
            worker_threads,
        )
    return profile


def ensure_output_dirs(output_root=POSTPROCESSING_ROOT):
    for directory in (
        Path(output_root) / "png",
        Path(output_root) / "jpg",
        Path(output_root) / "json",
        Path(output_root) / "geojson",
        Path(output_root) / "raster",
        Path(output_root) / "logs",
    ):
        directory.mkdir(parents=True, exist_ok=True)


def clean_postprocessing_stale_outputs(output_root=POSTPROCESSING_ROOT):
    root = Path(output_root)
    removed = []
    for subdir in ("geojson", "raster", "png", "jpg", "json"):
        directory = root / subdir
        if not directory.exists():
            continue
        for path in directory.iterdir():
            if path.is_file():
                path.unlink()
                removed.append(path)
        if subdir == "geojson":
            try:
                next(directory.iterdir())
            except StopIteration:
                directory.rmdir()
    logs_dir = root / "logs"
    if logs_dir.exists():
        for pattern in ("rerun_*", "_debug_*"):
            for path in logs_dir.glob(pattern):
                if path.is_file():
                    path.unlink()
                    removed.append(path)
    return removed


def _first_present(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _json_scalar(value):
    if isinstance(value, np.generic):
        return value.item()
    return value


def _build_tidal_run_summary(final_result, fallback_reference_metadata=None):
    postprocess = final_result.get("postprocess") or {}
    datum = postprocess.get("tidal_datum_correction") or {}
    guide = postprocess.get("temporal_reference_guide") or {}
    reference = guide.get("reference") or fallback_reference_metadata or {}
    dynamics = guide.get("tidal_dynamics") or {}
    reference_normalization = (
        guide.get("reference_tide_normalization")
        or dynamics.get("reference_tide_normalization")
        or {}
    )

    target_tide = _first_present(
        dynamics.get("target_tide_level_m"),
        reference_normalization.get("target_tide_level_m"),
        reference.get("target_tide_level_m"),
        datum.get("tide_level_m"),
    )
    reference_tide = _first_present(
        dynamics.get("reference_tide_level_m"),
        reference_normalization.get("reference_tide_level_m"),
        reference.get("tide_level_m"),
    )
    tide_delta = _first_present(dynamics.get("tide_delta_abs_m"))
    if tide_delta is None and target_tide is not None and reference_tide is not None:
        tide_delta = abs(float(target_tide) - float(reference_tide))

    summary = {
        "target_tide_level_m": target_tide,
        "reference_tide_level_m": reference_tide,
        "tide_delta_abs_m": tide_delta,
        "tide_method": _first_present(
            dynamics.get("tide_method"),
            reference_normalization.get("tide_method"),
            datum.get("tide_method"),
            reference.get("target_tide_method"),
            reference.get("tide_method"),
        ),
        "target_tide_valid": _first_present(
            dynamics.get("target_tide_valid"),
            reference_normalization.get("target_tide_valid"),
            reference.get("target_tide_valid"),
            datum.get("tide_valid"),
        ),
        "reference_tide_valid": _first_present(
            dynamics.get("reference_tide_valid"),
            reference_normalization.get("reference_tide_valid"),
            reference.get("tide_valid"),
        ),
        "target_tide_source": _first_present(
            dynamics.get("target_tide_source"),
            reference_normalization.get("target_tide_source"),
            datum.get("tide_source"),
            reference.get("target_tide_source"),
        ),
        "reference_tide_source": _first_present(
            dynamics.get("reference_tide_source"),
            reference_normalization.get("reference_tide_source"),
            reference.get("tide_source"),
        ),
        "target_tide_source_quality": _first_present(
            dynamics.get("target_tide_source_quality"),
            reference_normalization.get("target_tide_source_quality"),
            datum.get("tide_source_quality"),
            reference.get("target_tide_source_quality"),
        ),
        "reference_tide_source_quality": _first_present(
            dynamics.get("reference_tide_source_quality"),
            reference_normalization.get("reference_tide_source_quality"),
            reference.get("tide_source_quality"),
        ),
        "target_tide_reference_datum": _first_present(
            dynamics.get("target_tide_reference_datum"),
            reference_normalization.get("target_tide_reference_datum"),
            datum.get("tide_reference_datum"),
            reference.get("target_tide_reference_datum"),
        ),
        "reference_tide_reference_datum": _first_present(
            dynamics.get("reference_tide_reference_datum"),
            reference_normalization.get("reference_tide_reference_datum"),
            reference.get("tide_reference_datum"),
        ),
        "target_tide_warning": _first_present(reference.get("target_tide_warning"), datum.get("warning")),
        "reference_tide_warning": reference.get("tide_warning"),
        "warning": datum.get("warning"),
        "datum_correction_applied": datum.get("applied", False),
        "target_datum_m": datum.get("target_datum_m"),
        "datum_tide_delta_m": datum.get("tide_delta_m"),
        "mean_abs_shift_m": datum.get("mean_abs_shift_m"),
        "max_abs_shift_m": datum.get("max_abs_shift_m"),
        "mean_theoretical_shift_m": datum.get("mean_theoretical_shift_m"),
        "max_theoretical_shift_m": datum.get("max_theoretical_shift_m"),
        "mean_local_slope_percent": datum.get("mean_local_slope_percent"),
        "points_shifted": datum.get("points_shifted"),
        "points_skipped": datum.get("points_skipped"),
        "points_clipped_to_max_shift": datum.get("points_clipped_to_max_shift"),
        "reference_tide_normalization_applied": reference_normalization.get("applied", False),
        "reference_mean_abs_shift_m": reference_normalization.get("mean_abs_shift_m"),
        "reference_max_abs_shift_m": reference_normalization.get("max_abs_shift_m"),
    }
    return {key: _json_scalar(value) for key, value in summary.items()}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run the Docker-focused remote STAC shoreline extraction pipeline."
    )
    parser.add_argument(
        "--date",
        type=str,
        required=True,
        help="Target acquisition date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--reference-date",
        type=str,
        required=True,
        help="Reference acquisition date in YYYY-MM-DD format for temporal guidance.",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help=(
            "Root directory for this run. Outputs are written below <output-root>/postprocessing "
            "and <output-root>/demo; defaults to data/output."
        ),
    )
    parser.add_argument(
        "--reference-cache-dir",
        default=None,
        help=(
            "Optional shared cache for the tide-normalized reference shoreline. "
            "Useful for sequential batches because the same reference need not be re-read for every target."
        ),
    )
    parser.add_argument(
        "--aoi-geojson",
        type=str,
        default=None,
        help="AOI GeoJSON Polygon string. Falls back to PIPELINE_AOI_GEOJSON from .env.copernicus.",
    )
    parser.add_argument(
        "--stac-api-url",
        type=str,
        default=None,
        help=f"STAC API URL. Default: {DEFAULT_STAC_API_URL}",
    )
    parser.add_argument(
        "--cloud-cover-max",
        type=float,
        default=80.0,
        help="Maximum cloud cover percentage for STAC scene selection.",
    )
    parser.add_argument(
        "--dem-path",
        default=None,
        help="Optional DEM GeoTIFF path. Copernicus DEM is auto-resolved when omitted.",
    )
    parser.add_argument(
        "--clear-mask-source",
        choices=["scl_or_qa", "spectral"],
        default="scl_or_qa",
        help=(
            "Clear-mask source for the target scene. `scl_or_qa` uses the remote SCL asset "
            "when available; `spectral` is a deterministic fallback for slow or unavailable SCL reads."
        ),
    )
    parser.add_argument(
        "--enable-tidal-correction",
        action="store_true",
        help=(
            "Normalize the final shoreline to a common datum after temporal guidance. "
            "Reference shorelines are always normalized to the target tide when valid tide metadata is available."
        ),
    )
    parser.add_argument(
        "--tide-method",
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["tide_method"],
        choices=["auto", "open_meteo", "pyTMD", "harmonic", "static", "csv"],
        help=(
            "Tide source used for reference-to-target normalization and optional final datum correction. "
            "`auto` prefers an observation CSV from TIDE_OBSERVATION_CSV, then Open-Meteo Marine sea-level model, "
            "then pyTMD if configured, and only then a low-quality harmonic fallback."
        ),
    )
    parser.add_argument(
        "--target-datum-m",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["target_datum_m"],
        help="Target vertical datum elevation in meters for final shoreline normalization.",
    )
    parser.add_argument(
        "--tidal-slope-source",
        choices=["fixed", "dem"],
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["slope_source"],
        help=(
            "Beach slope source for tidal horizontal shift. `fixed` uses the empirical Da Nang "
            "beach-slope assumption; `dem` uses the local Copernicus/DEM gradient."
        ),
    )
    parser.add_argument(
        "--beach-slope-percent",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["beach_slope_percent"],
        help=(
            "Empirical beach slope in percent used when --tidal-slope-source=fixed "
            "(default: 2.25%%, midpoint of the 1.5--3%% Da Nang range)."
        ),
    )
    parser.add_argument(
        "--min-tidal-slope-percent",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["min_slope_percent"],
        help="Minimum coastal slope percent used to regularize tidal horizontal shift.",
    )
    parser.add_argument(
        "--max-tidal-shift-m",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["max_shift_m"],
        help="Maximum horizontal shoreline shift in meters during tidal normalization.",
    )
    parser.add_argument(
        "--max-tidal-reference-elevation-m",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["max_reference_elevation_m"],
        help="Only correct shoreline vertices whose local DEM elevation stays within this coastal band.",
    )
    parser.add_argument(
        "--tidal-slope-window-px",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["robust_slope_window_px"],
        help=(
            "Half-window radius in pixels for the DEM slope estimate; used only when "
            "--tidal-slope-source=dem."
        ),
    )
    parser.add_argument(
        "--tidal-slope-percentile",
        type=float,
        default=DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["robust_slope_percentile"],
        help=(
            "Percentile of DEM slope values inside the local window; used only when "
            "--tidal-slope-source=dem."
        ),
    )
    parser.add_argument(
        "--max-reference-tide-delta-m",
        type=float,
        default=DEFAULT_TEMPORAL_REFERENCE_CONFIG["max_reference_tide_delta_m"],
        help=(
            "Fallback tide-delta threshold used only when the temporal reference shoreline "
            "cannot be normalized geometrically to the target tide."
        ),
    )
    parser.add_argument(
        "--slope-penalty-weight",
        type=float,
        default=DEFAULT_SLOPE_LOGIT_CONFIG["weight"],
        help="Slope penalty weight applied to the water logit over elevated steep terrain.",
    )
    parser.add_argument(
        "--slope-threshold-deg",
        type=float,
        default=DEFAULT_SLOPE_LOGIT_CONFIG["slope_threshold_deg"],
        help="Slope threshold in degrees above which the topographic penalty starts applying.",
    )
    parser.add_argument(
        "--elevation-threshold-m",
        type=float,
        default=DEFAULT_SLOPE_LOGIT_CONFIG["elevation_threshold_m"],
        help="Only apply the slope penalty above this elevation threshold in meters.",
    )
    parser.add_argument(
        "--max-slope-penalty",
        type=float,
        default=DEFAULT_SLOPE_LOGIT_CONFIG["max_penalty"],
        help="Maximum logit penalty contributed by the DEM slope prior.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Runtime log level.",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help=f"Optional log file path. Default: {DEFAULT_LOG_FILE}",
    )
    parser.add_argument(
        "--memory-limit-mb",
        type=int,
        default=None,
        help="Target runtime memory budget in MB.",
    )
    parser.add_argument(
        "--memory-profile",
        default=None,
        choices=["2.5gb"],
        help="Convenience memory profile. `2.5gb` maps to --memory-limit-mb 2560.",
    )
    return parser.parse_args()


def _canonicalize_shoreline_segment(segment, decimals=3):
    arr = np.asarray(segment, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[0] < 2:
        return None

    rounded = tuple(
        (round(float(x), decimals), round(float(y), decimals))
        for x, y in arr
    )
    reversed_rounded = tuple(reversed(rounded))
    return rounded if rounded <= reversed_rounded else reversed_rounded


def _affine_values(transform):
    if transform is None:
        return None
    if all(hasattr(transform, attr) for attr in ("a", "b", "c", "d", "e", "f")):
        return (transform.a, transform.b, transform.c, transform.d, transform.e, transform.f)
    try:
        values = tuple(transform)
    except TypeError:
        return None
    return values[:6]


def _scene_grids_match(scene_inputs, reference_scene_inputs):
    profile = scene_inputs.get("profile", {})
    reference_profile = reference_scene_inputs.get("profile", {})
    if tuple(scene_inputs["water_score"].shape) != tuple(reference_scene_inputs["water_score"].shape):
        return False
    if str(profile.get("crs")) != str(reference_profile.get("crs")):
        return False

    transform_values = _affine_values(profile.get("transform"))
    reference_transform_values = _affine_values(reference_profile.get("transform"))
    if transform_values is None or reference_transform_values is None:
        return True
    return bool(np.allclose(transform_values, reference_transform_values, atol=1e-6, rtol=0.0))


def _shoreline_signature(shorelines, decimals=3):
    signatures = []
    for segment in shorelines or ():
        canonical = _canonicalize_shoreline_segment(segment, decimals=decimals)
        if canonical is not None:
            signatures.append(canonical)
    return tuple(sorted(signatures))


def select_recommended_shoreline(results):
    temporal = results.get("awei_temporal")
    baseline = results.get("awei")
    if temporal is None and baseline is None:
        raise ValueError("No shoreline results are available for selection.")

    candidate_methods = {}
    for method_name, result in results.items():
        candidate_methods[method_name] = {
            "shoreline_count": len(result.get("shorelines", [])),
            "selected": False,
            "duplicate_of": None,
        }

    if temporal is not None and baseline is not None:
        if _shoreline_signature(temporal.get("shorelines")) == _shoreline_signature(baseline.get("shorelines")):
            candidate_methods["awei_temporal"]["duplicate_of"] = "awei"

    if temporal is not None and candidate_methods["awei_temporal"]["duplicate_of"] is None:
        selected_method = "awei_temporal"
        selection_reason = (
            "Selected awei_temporal because the target shoreline was completed "
            "with the tide-normalized temporal reference guide."
        )
    else:
        selected_method = "awei"
        if temporal is not None:
            selection_reason = (
                "Selected awei because the temporal-guided shoreline did not add "
                "a distinct improvement over the observed target shoreline."
            )
        else:
            selection_reason = "Selected awei as the canonical shoreline output."

    candidate_methods[selected_method]["selected"] = True
    return {
        "selected_method": selected_method,
        "selection_reason": selection_reason,
        "candidate_methods": candidate_methods,
    }


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def _publish_dashboard_aliases(dashboard_path, output_root=OUTPUT_ROOT):
    dashboard_path = Path(dashboard_path)
    output_root = Path(output_root)
    alias_paths = [
        output_root / "demo" / "index.html",
        output_root / "shoreline_pipeline_demo.html",
    ]
    for alias_path in alias_paths:
        alias_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dashboard_path, alias_path)
    return alias_paths


def _parse_aoi_geojson(geojson_str: str) -> dict:
    import ast
    import base64
    import re

    candidate_path = Path(geojson_str)
    if candidate_path.exists():
        payload = json.loads(candidate_path.read_text(encoding="utf-8"))
        if payload.get("type") == "Feature":
            payload = payload.get("geometry")
        if payload.get("type") != "Polygon":
            raise ValueError("--aoi-geojson must resolve to a GeoJSON Polygon.")
        return payload

    cleaned = geojson_str.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1]
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            payload = ast.literal_eval(cleaned)
        except (ValueError, SyntaxError):
            payload = None
        if isinstance(payload, dict):
            if payload.get("type") == "Feature":
                payload = payload.get("geometry")
            if not isinstance(payload, dict) or payload.get("type") != "Polygon":
                raise ValueError("--aoi-geojson must resolve to a GeoJSON Polygon.")
            return payload
        normalized = cleaned
        if "coordinates" in normalized and "type" in normalized:
            normalized = re.sub(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_:.-]*)(\s*:)', r'\1"\2"\3', normalized)
            normalized = re.sub(r'(:\s*)(Polygon|Feature)(\s*[,}])', r'\1"\2"\3', normalized)
            try:
                payload = json.loads(normalized)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                if payload.get("type") == "Feature":
                    payload = payload.get("geometry")
                if not isinstance(payload, dict) or payload.get("type") != "Polygon":
                    raise ValueError("--aoi-geojson must resolve to a GeoJSON Polygon.")
                return payload
        try:
            payload = json.loads(base64.b64decode(cleaned).decode("utf-8"))
        except Exception as exc:
            raise ValueError(
                "Invalid --aoi-geojson: use a .geojson file path, inline GeoJSON, or base64-encoded JSON."
            ) from exc
    if payload.get("type") == "Feature":
        payload = payload.get("geometry")
    if not isinstance(payload, dict) or payload.get("type") != "Polygon":
        raise ValueError("--aoi-geojson must resolve to a GeoJSON Polygon.")
    return payload


def _resolve_aoi_geojson(args) -> dict:
    if getattr(args, "aoi_geojson", None):
        return _parse_aoi_geojson(args.aoi_geojson)
    return DEFAULT_AOI_GEOJSON


def _log_separator(logger, char="=", width=78):
    logger.info(char * width)


def _log_section_header(logger, title):
    _log_separator(logger)
    logger.info("  %s", title)
    _log_separator(logger, "-")


def _log_phase(logger, number, title):
    _log_separator(logger)
    logger.info("  PHASE %d/4 - %s", number, title)
    _log_separator(logger, "-")


def _search_best_remote_item(aoi_geojson, *, date, stac_api_url, cloud_cover_max):
    items = search_sentinel2_items(
        aoi_geojson,
        start_date=date,
        end_date=date,
        max_items=10,
        stac_api_url=stac_api_url,
        cloud_cover_max=cloud_cover_max,
    )
    if not items:
        raise RuntimeError(f"No STAC items found for {date}.")
    return select_best_item(items, prefer_low_cloud=True, aoi_geojson=aoi_geojson)


def _load_remote_scene(
    stac_item,
    *,
    aoi_geojson,
    dem_path,
    topography_config,
    datum_correction_config,
    clear_mask_source,
):
    asset_urls = get_band_asset_urls(
        stac_item,
        required_bands=["B02", "B03", "B04", "B08", "B11", "B12", "SCL"],
    )
    scene_id = stac_item.get("id", "unknown")
    scene_inputs = load_water_detection_scene_remote(
        asset_urls,
        scene_id=scene_id,
        geojson_aoi=aoi_geojson,
        crop_window=None,
        dem_path=dem_path,
        topography_config=topography_config,
        datum_correction_config=datum_correction_config,
        clear_mask_source=clear_mask_source,
    )
    return scene_inputs, asset_urls


def _scene_grid_signature(scene_inputs):
    profile = scene_inputs.get("profile", {})
    transform = profile.get("transform")
    values = _affine_values(transform)
    return {
        "shape": list(np.asarray(scene_inputs.get("water_score")).shape),
        "crs": str(profile.get("crs")),
        "transform": list(values) if values is not None else None,
    }


def _reference_cache_path(args, aoi_geojson, reference_item):
    cache_dir = getattr(args, "reference_cache_dir", None)
    if not cache_dir:
        return None
    key = {
        "reference_date": args.reference_date,
        "reference_scene_id": reference_item.get("id"),
        "aoi": aoi_geojson,
    }
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return Path(cache_dir) / f"reference_{args.reference_date}_{digest}.json"


def _load_reference_cache(cache_path, scene_inputs, logger):
    if cache_path is None or not cache_path.exists():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if payload.get("target_grid") != _scene_grid_signature(scene_inputs):
            logger.info("Reference cache ignored because the target grid changed: %s", cache_path)
            return None
        cached_result = payload["result"]
        cached_result["shorelines"] = [
            np.asarray(segment, dtype=np.float32)
            for segment in cached_result.get("shorelines", [])
        ]
        logger.info(
            "Loaded tide-normalized reference shoreline from cache: %s | scene_id=%s",
            cache_path,
            payload.get("reference_scene_id"),
        )
        return {
            "scene_inputs": None,
            "result": cached_result,
            "metadata": payload["metadata"],
        }
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring invalid reference cache %s: %s", cache_path, exc)
        return None


def _write_reference_cache(cache_path, scene_inputs, reference_item, reference_result, reference_metadata):
    if cache_path is None:
        return
    cached_result = {
        "method": reference_result.get("method"),
        "shorelines": [np.asarray(segment, dtype=np.float32).tolist() for segment in reference_result.get("shorelines", [])],
        "display_label": reference_result.get("display_label"),
        "display_range": list(reference_result.get("display_range", (0.0, 1.0))),
        "title": reference_result.get("title"),
        "postprocess": reference_result.get("postprocess", {}),
    }
    payload = {
        "schema_version": "1.0",
        "reference_scene_id": reference_item.get("id"),
        "target_grid": _scene_grid_signature(scene_inputs),
        "result": cached_result,
        "metadata": reference_metadata,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _write_json(cache_path, payload)


def _load_temporal_reference_result_remote(
    args,
    logger,
    scene_inputs,
    *,
    aoi_geojson,
    stac_api_url,
):
    reference_item = _search_best_remote_item(
        aoi_geojson,
        date=args.reference_date,
        stac_api_url=stac_api_url,
        cloud_cover_max=args.cloud_cover_max,
    )
    cache_path = _reference_cache_path(args, aoi_geojson, reference_item)
    cached_bundle = _load_reference_cache(cache_path, scene_inputs, logger)
    if cached_bundle is not None:
        return cached_bundle

    logger.info("Loading remote temporal reference scene: %s", reference_item.get("id", "unknown"))
    reference_scene_inputs, _ = _load_remote_scene(
        reference_item,
        aoi_geojson=aoi_geojson,
        dem_path=None,
        topography_config={"enabled": False},
        datum_correction_config={"enabled": False},
        clear_mask_source="spectral",
    )
    if not _scene_grids_match(scene_inputs, reference_scene_inputs):
        raise RuntimeError(
            "Temporal reference scene does not match the target AOI grid; choose a closer reference scene."
        )

    reference_observed_result = run_awei_water_detection(
        reference_scene_inputs,
        exclude_masked_vertices=True,
    )
    reference_completed_result = run_awei_water_detection(
        reference_scene_inputs,
        exclude_masked_vertices=False,
    )
    reference_results = {"awei": reference_observed_result}
    reference_results = _apply_temporal_reference_guide(
        reference_results,
        reference_scene_inputs,
        reference_completed_result,
        target_method="awei",
        metadata_key="reference_completion",
        max_endpoint_distance_m=650.0,
        max_bridge_length_m=3000.0,
        min_cloud_bridge_ratio=0.05,
        missing_distance_px=45.0,
        allow_clear_supplement=False,
        max_reference_tide_delta_m=999.0,
    )
    reference_result = reference_results["awei"]
    reference_result = _extend_shoreline_endpoints_to_image_boundary(
        reference_result,
        reference_scene_inputs["water_score"].shape,
    )

    reference_dt = get_stac_item_datetime(reference_item)
    reference_location = infer_scene_location(reference_scene_inputs["profile"])
    reference_tide = validate_tide_data(
        reference_dt,
        reference_location,
        method=args.tide_method,
    )
    reference_metadata = {
        "safe_path": None,
        "scene_id": reference_item.get("id", "unknown"),
        "method": reference_result.get("method"),
        "shoreline_segments": len(reference_result.get("shorelines", [])),
        "clear_ratio": float(np.mean(reference_scene_inputs.get("clear_mask", True))),
        "clear_mask_source": reference_scene_inputs.get("clear_mask_source"),
        "shoreline_vertex_exclusion": "hybrid_observed_plus_cloud_gap_completion",
        "tide_level_m": float(reference_tide.get("tide_level", 0.0)),
        "tide_valid": bool(reference_tide.get("valid", False)),
        "tide_method": args.tide_method,
        "tide_warning": reference_tide.get("warning"),
        "tide_source": reference_tide.get("source"),
        "tide_source_quality": reference_tide.get("source_quality"),
        "tide_reference_datum": reference_tide.get("reference_datum"),
        "tide_fallback_used": bool(reference_tide.get("fallback_used", False)),
        "tide_source_detail": reference_tide.get("source_detail"),
        "tide_model_grid_latitude": reference_tide.get("model_grid_latitude"),
        "tide_model_grid_longitude": reference_tide.get("model_grid_longitude"),
        "wave_height_m": reference_tide.get("wave_height_m"),
        "wave_period_s": reference_tide.get("wave_period_s"),
        "wave_direction_deg": reference_tide.get("wave_direction_deg"),
        "wind_wave_height_m": reference_tide.get("wind_wave_height_m"),
        "swell_wave_height_m": reference_tide.get("swell_wave_height_m"),
        "ocean_current_velocity_kmh": reference_tide.get("ocean_current_velocity_kmh"),
        "sea_state_quality": reference_tide.get("sea_state_quality"),
        "sea_state_warning": reference_tide.get("sea_state_warning"),
        "reference_date": args.reference_date,
        "source_mode": "remote_stac",
        "acquired_at": reference_dt.isoformat() if reference_dt else None,
    }
    logger.info(
        "Remote temporal reference ready: scene_id=%s | shorelines=%d | clear_ratio=%.3f | tide_valid=%s | tide_source=%s",
        reference_metadata["scene_id"],
        reference_metadata["shoreline_segments"],
        reference_metadata["clear_ratio"],
        reference_metadata["tide_valid"],
        reference_metadata["tide_source"],
    )
    _write_reference_cache(
        cache_path,
        scene_inputs,
        reference_item,
        reference_result,
        reference_metadata,
    )
    return {
        "scene_inputs": reference_scene_inputs,
        "result": reference_result,
        "metadata": reference_metadata,
    }


def run_pipeline(args, logger):
    pipeline_root = Path(getattr(args, "output_root", None) or OUTPUT_ROOT)
    output_root = pipeline_root / "postprocessing"
    png_dir = output_root / "png"
    demo_dir = pipeline_root / "demo"
    phase_images = []
    output_items = []
    method_outputs = {}

    ensure_output_dirs(output_root=output_root)
    removed_stale_outputs = clean_postprocessing_stale_outputs(output_root)
    if removed_stale_outputs:
        logger.info("Removed %d stale postprocessing artifact(s)", len(removed_stale_outputs))

    slope_logit_config = {
        "enabled": True,
        "weight": float(args.slope_penalty_weight),
        "slope_threshold_deg": float(args.slope_threshold_deg),
        "elevation_threshold_m": float(args.elevation_threshold_m),
        "max_penalty": float(args.max_slope_penalty),
    }
    datum_correction_config = {
        "enabled": bool(args.enable_tidal_correction),
        "tide_method": args.tide_method,
        "target_datum_m": float(args.target_datum_m),
        "reference_tide_normalization_enabled": True,
        "slope_source": args.tidal_slope_source,
        "beach_slope_percent": float(args.beach_slope_percent),
        "beach_slope_reference_range_percent": list(
            DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG["beach_slope_reference_range_percent"]
        ),
        "min_slope_percent": float(args.min_tidal_slope_percent),
        "max_shift_m": float(args.max_tidal_shift_m),
        "max_reference_elevation_m": float(args.max_tidal_reference_elevation_m),
        "shift_smoothing_sigma_vertices": float(
            DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG.get("shift_smoothing_sigma_vertices", 3.0)
        ),
        "robust_slope_window_px": float(args.tidal_slope_window_px),
        "robust_slope_percentile": float(args.tidal_slope_percentile),
    }
    shoreline_refinement_config = {
        **DEFAULT_SHORELINE_REFINEMENT_CONFIG,
        "enabled": True,
    }

    aoi_geojson = _resolve_aoi_geojson(args)
    stac_api_url = args.stac_api_url or DEFAULT_STAC_API_URL

    _log_separator(logger)
    logger.info("  SHORELINE EXTRACTION PIPELINE - REMOTE STAC MODE")
    logger.info("  AOI + target date + reference date + tidal-normalized temporal guide")
    _log_separator(logger)

    _log_phase(logger, 1, "SCENE DISCOVERY AND AOI RGB")
    logger.info("AOI: %s", format_aoi_geojson_arg(aoi_geojson)[:120])
    logger.info("Target date: %s", args.date)
    logger.info("Reference date: %s", args.reference_date)
    logger.info("STAC API: %s", stac_api_url)

    target_item = _search_best_remote_item(
        aoi_geojson,
        date=args.date,
        stac_api_url=stac_api_url,
        cloud_cover_max=args.cloud_cover_max,
    )
    target_dt = get_stac_item_datetime(target_item)
    scene_id = target_item.get("id", "unknown")
    safe_path = Path(
        f"{(target_dt.strftime('%Y%m%dT%H%M%S') if target_dt else args.date.replace('-', ''))}_{scene_id}.SAFE"
    )
    logger.info(
        "Selected target item: %s | datetime=%s | cloud_cover=%s",
        scene_id,
        target_dt.isoformat() if target_dt else "unknown",
        target_item.get("properties", {}).get("eo:cloud_cover", "N/A"),
    )

    scene_inputs, asset_urls = _load_remote_scene(
        target_item,
        aoi_geojson=aoi_geojson,
        dem_path=args.dem_path,
        topography_config=slope_logit_config,
        datum_correction_config=datum_correction_config,
        clear_mask_source=args.clear_mask_source,
    )
    logger.info("Loaded target scene from remote COG assets.")
    for band_name in ("B02", "B03", "B04", "B08", "B11", "B12", "SCL"):
        asset_url = asset_urls.get(band_name, "N/A")
        logger.info("  %s: %s", band_name, f"{asset_url[:80]}..." if asset_url != "N/A" else asset_url)

    log_scene_summary(logger, scene_inputs)
    raster_outputs = save_scene_raster_artifacts(scene_inputs, output_root)
    logger.info("Saved %d georeferenced raster artifact(s).", len(raster_outputs))
    phase1_rgb = save_rgb_png(scene_inputs["raw_rgb"], png_dir / "phase1_aoi_rgb.png")
    phase_images.append(
        {
            "number": 1,
            "title": "AOI RGB input",
            "description": "Remote Sentinel-2 target scene cropped to the configured AOI.",
            "path": phase1_rgb,
        }
    )

    _log_section_header(logger, "PIPELINE CONFIGURATION")
    logger.info(
        "Slope-aware logit penalty: weight=%.2f | slope_threshold=%.1f deg | elevation_threshold=%.1f m",
        slope_logit_config["weight"],
        slope_logit_config["slope_threshold_deg"],
        slope_logit_config["elevation_threshold_m"],
    )
    logger.info(
        "Reference tide normalization: enabled=True | tide_method=%s | max_shift=%.1f m",
        datum_correction_config["tide_method"],
        datum_correction_config["max_shift_m"],
    )
    if datum_correction_config["enabled"]:
        logger.info(
            "Final datum correction: target_datum=%.2f m | slope_source=%s | beach_slope=%.2f%% | min_slope=%.2f%% | slope_window=%.1f px | slope_percentile=%.1f",
            datum_correction_config["target_datum_m"],
            datum_correction_config["slope_source"],
            datum_correction_config["beach_slope_percent"],
            datum_correction_config["min_slope_percent"],
            datum_correction_config["robust_slope_window_px"],
            datum_correction_config["robust_slope_percentile"],
        )

    _log_phase(logger, 2, "TEMPORAL REFERENCE PREPARATION")

    _log_section_header(logger, "TEMPORAL REFERENCE GUIDE")
    temporal_reference_bundle = _load_temporal_reference_result_remote(
        args,
        logger,
        scene_inputs,
        aoi_geojson=aoi_geojson,
        stac_api_url=stac_api_url,
    )
    temporal_reference_result = temporal_reference_bundle["result"]
    temporal_reference_metadata = temporal_reference_bundle["metadata"]

    _log_phase(logger, 3, "POSTPROCESSING AND FINAL SHORELINE")
    results = run_method_suite(
        scene_inputs,
        enable_reconstruction=False,
        safe_path=safe_path,
        dem_path=args.dem_path,
        reconstruction_config=None,
        datum_correction_config=datum_correction_config,
        shoreline_refinement_config=shoreline_refinement_config,
        temporal_reference_result=temporal_reference_result,
        temporal_reference_metadata=temporal_reference_metadata,
        max_reference_tide_delta_m=args.max_reference_tide_delta_m,
    )
    log_method_results_summary(logger, results)

    _log_section_header(logger, "SHORELINE SELECTION")
    shoreline_selection = select_recommended_shoreline(results)
    selected_method = shoreline_selection["selected_method"]
    final_result = results[selected_method]
    final_tidal_summary = _build_tidal_run_summary(
        final_result,
        fallback_reference_metadata=temporal_reference_metadata,
    )
    shoreline_selection = {
        **shoreline_selection,
        "tidal_summary": final_tidal_summary,
    }
    logger.info("Selected method: %s", selected_method)
    logger.info("Reason: %s", shoreline_selection["selection_reason"])

    _log_section_header(logger, "SAVING OUTPUTS")
    target_awei_outputs = save_method_artifacts(
        scene_inputs,
        results["awei"],
        output_root=output_root,
        scene_id=None,
        file_stem="target_awei",
    )
    phase_images.append(
        {
            "number": 2,
            "title": "Target shoreline before guide",
            "description": "Observed target-date shoreline before temporal reference supplementation.",
            "path": target_awei_outputs["map_png"],
        }
    )

    if "awei_temporal" in results and selected_method != "awei_temporal":
        temporal_awei_outputs = save_method_artifacts(
            scene_inputs,
            results["awei_temporal"],
            output_root=output_root,
            scene_id=None,
        )
        output_items.append(("awei_temporal", temporal_awei_outputs))
        method_outputs["awei_temporal"] = temporal_awei_outputs

    export_awei_map(
        final_result["display_field"],
        png_dir / "postprocessed_water_score_map.png",
        colorbar_label=f"{scene_inputs.get('water_index_name', 'Water')} score",
        title=f"{scene_inputs.get('water_index_name', 'Water')} Score Map",
    )
    method_outputs["awei"] = target_awei_outputs
    final_outputs = save_method_artifacts(
        scene_inputs,
        final_result,
        output_root=output_root,
        scene_id=None,
        file_stem="postprocessed",
    )
    _write_json(output_root / "json" / "postprocessing_selection.json", shoreline_selection)
    output_items.append(("postprocessed", final_outputs))
    method_outputs["postprocessed"] = final_outputs
    phase_images.append(
        {
            "number": 3,
            "title": "Final postprocessed shoreline",
            "description": shoreline_selection["selection_reason"],
            "path": final_outputs["map_png"],
        }
    )
    tidal_overlay_path = final_outputs.get("tidal_correction_overlay")
    if tidal_overlay_path and Path(tidal_overlay_path).exists():
        phase_images.append(
            {
                "number": 4,
                "title": "Cap nhat hieu chinh thuy trieu",
                "description": "",
                "path": tidal_overlay_path,
            }
        )

    dashboard_path = write_phase_dashboard(
        demo_dir / "shoreline_pipeline_demo.html",
        scene_id=scene_id,
        source_label="Remote STAC COG / HTTP range GET",
        phase_images=phase_images,
        selection_reason=shoreline_selection["selection_reason"],
        tidal_summary=final_tidal_summary,
    )
    dashboard_aliases = _publish_dashboard_aliases(dashboard_path, output_root=pipeline_root)

    run_manifest = {
        "schema_version": "1.0",
        "status": "success",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "output_root": pipeline_root.as_posix(),
        "postprocessing_root": output_root.as_posix(),
        "target": {
            "date": args.date,
            "scene_id": scene_id,
            "acquired_at_utc": target_dt.isoformat() if target_dt else None,
            "scene_cloud_cover_pct": target_item.get("properties", {}).get("eo:cloud_cover"),
        },
        "reference": {
            "date": args.reference_date,
            "scene_id": temporal_reference_metadata.get("scene_id"),
            "acquired_at_utc": temporal_reference_metadata.get("acquired_at"),
            "tide_level_m": temporal_reference_metadata.get("tide_level_m"),
        },
        "configuration": {
            "aoi_geojson": aoi_geojson,
            "stac_api_url": stac_api_url,
            "cloud_cover_max": args.cloud_cover_max,
            "clear_mask_source": args.clear_mask_source,
            "enable_tidal_correction": args.enable_tidal_correction,
            "tide_method": args.tide_method,
            "target_datum_m": args.target_datum_m,
            "min_tidal_slope_percent": args.min_tidal_slope_percent,
            "max_tidal_shift_m": args.max_tidal_shift_m,
            "max_tidal_reference_elevation_m": args.max_tidal_reference_elevation_m,
            "tidal_slope_window_px": args.tidal_slope_window_px,
            "tidal_slope_percentile": args.tidal_slope_percentile,
            "max_reference_tide_delta_m": args.max_reference_tide_delta_m,
            "slope_penalty_weight": args.slope_penalty_weight,
            "slope_threshold_deg": args.slope_threshold_deg,
            "elevation_threshold_m": args.elevation_threshold_m,
            "max_slope_penalty": args.max_slope_penalty,
            "memory_limit_mb": args.memory_limit_mb,
            "memory_profile": args.memory_profile,
            "reference_cache_dir": args.reference_cache_dir,
        },
        "scene_grid": {
            "width": scene_inputs.get("profile", {}).get("width"),
            "height": scene_inputs.get("profile", {}).get("height"),
            "crs": str(scene_inputs.get("profile", {}).get("crs")),
        },
        "artifacts": {
            "rasters": raster_outputs,
            "methods": {
                method: {key: str(value) for key, value in outputs.items()}
                for method, outputs in method_outputs.items()
            },
            "dashboard": str(dashboard_path),
            "dashboard_aliases": [str(path) for path in dashboard_aliases],
            "selection_json": str(output_root / "json" / "postprocessing_selection.json"),
        },
    }
    _write_json(output_root / "json" / "run_manifest.json", run_manifest)

    _log_separator(logger)
    logger.info("  PIPELINE COMPLETE")
    _log_separator(logger, "-")
    for label, outputs in output_items:
        logger.info("  [%s] map png: %s", label, outputs["map_png"])
    logger.info("  Dashboard: %s", dashboard_path)
    for alias_path in dashboard_aliases:
        logger.info("  Dashboard alias: %s", alias_path)
    logger.info("  Selection JSON: %s", output_root / "json" / "postprocessing_selection.json")
    logger.info("  Selected source: %s | %s", selected_method, shoreline_selection["selection_reason"])
    _log_separator(logger)

    return {
        "scene_path": safe_path,
        "scene_id": scene_id,
        "results": results,
        "outputs": method_outputs,
        "shoreline_selection": shoreline_selection,
        "postprocessed_shoreline": final_result,
        "final_outputs": final_outputs,
        "temporal_reference": (
            ((final_result.get("postprocess") or {}).get("temporal_reference_guide") or {}).get("reference")
            or temporal_reference_metadata
        ),
        "tidal_summary": final_tidal_summary,
        "phase_dashboard": dashboard_path,
        "phase_dashboard_aliases": dashboard_aliases,
    }


def run(args=None, logger=None):
    args = args or parse_args()
    logger = logger or logging.getLogger(__name__)
    return run_pipeline(args, logger)


def _load_env_copernicus():
    env_path = Path(__file__).resolve().parents[2] / ".env.copernicus"
    if not env_path.exists():
        return {}
    values = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _resolve_env(key, env_file_values):
    value = env_file_values.get(key)
    if value in (None, ""):
        value = os.environ.get(key)
    return value if value else None


def _apply_env_overrides(args, env_values):
    applied = {}
    if args.stac_api_url is None:
        url = _resolve_env("COPERNICUS_STAC_API_URL", env_values)
        if url:
            args.stac_api_url = url
            applied["stac_api_url"] = True
    if args.aoi_geojson is None:
        geojson = _resolve_env("PIPELINE_AOI_GEOJSON", env_values)
        if geojson:
            args.aoi_geojson = geojson
            applied["aoi_geojson"] = True
    if args.reference_cache_dir is None:
        cache_dir = _resolve_env("REFERENCE_CACHE_DIR", env_values)
        if cache_dir:
            args.reference_cache_dir = cache_dir
            applied["reference_cache_dir"] = True
    for key in (
        "GDAL_HTTP_CONNECTTIMEOUT",
        "GDAL_HTTP_TIMEOUT",
        "GDAL_HTTP_LOW_SPEED_LIMIT",
        "GDAL_HTTP_LOW_SPEED_TIME",
        "GDAL_HTTP_MULTIRANGE",
        "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES",
    ):
        if not os.environ.get(key) and env_values.get(key):
            os.environ[key] = env_values[key]
            applied[key.lower()] = True
    return applied


def main():
    args = parse_args()
    env_values = _load_env_copernicus()
    applied = _apply_env_overrides(args, env_values)
    if args.memory_profile == "2.5gb" and args.memory_limit_mb is None:
        args.memory_limit_mb = MEMORY_PROFILE_2_5GB_MB

    log_file = Path(args.log_file) if args.log_file else DEFAULT_LOG_FILE
    logger = configure_runtime_logging(
        __name__,
        level=args.log_level,
        log_file=log_file,
    )
    configure_memory_profile(args.memory_limit_mb, logger=logger)
    if applied:
        logger.info(
            "Env overrides applied from .env.copernicus / os.environ: %s",
            ", ".join(f"{key}=True" for key in sorted(applied)),
        )
    try:
        run(args=args, logger=logger)
    except Exception:
        logger.exception("Water detection pipeline failed.")
        raise


if __name__ == "__main__":
    main()
