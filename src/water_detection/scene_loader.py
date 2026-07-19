import warnings
from pathlib import Path

import numpy as np
from rasterio.enums import Resampling
from rasterio.windows import Window, transform as window_transform

from src.config.config import DEFAULT_SLOPE_LOGIT_CONFIG, DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG
from src.features.indices import compute_mndwi, compute_ndwi
from src.io.s2_reader import (
    get_band_profile,
    get_band_profile_remote,
    load_s2_bands,
    load_s2_bands_remote,
    read_band_remote,
)
from src.model.probability import compute_probability, compute_slope_logit_penalty
from src.preprocessing.aoi import calculate_crop_window
from src.preprocessing.masking import (
    build_clear_mask,
    build_scl_clear_mask,
    build_land_mask,
    load_clear_mask,
)
from src.preprocessing.radiometric import to_reflectance
from src.reconstruction.dem_integration import (
    compute_slope_from_dem,
    estimate_profile_pixel_size,
    fetch_copernicus_dem_for_profile,
    load_dem_data,
)


def _crop_profile(profile, crop_window):
    if crop_window is None:
        return profile

    x, y, width, height = crop_window
    new_profile = profile.copy()
    new_profile.update(
        {
            "height": height,
            "width": width,
            "transform": window_transform(Window(x, y, width, height), profile["transform"]),
        }
    )
    return new_profile


def _stretch_channel(channel, valid_mask):
    channel = np.asarray(channel, dtype=np.float32)
    valid_values = channel[np.asarray(valid_mask, dtype=bool)]
    if valid_values.size == 0:
        return np.clip(channel, 0.0, 1.0)

    lo = float(np.percentile(valid_values, 2))
    hi = float(np.percentile(valid_values, 98))
    if hi <= lo:
        hi = lo + 1e-6
    return np.clip((channel - lo) / (hi - lo), 0.0, 1.0)


def _build_visual_rgb(b02, b03, b04, nodata_mask):
    rgb = to_reflectance(np.stack([b04, b03, b02], axis=-1))
    valid_mask = ~np.asarray(nodata_mask, dtype=bool)

    vis_rgb = np.empty_like(rgb, dtype=np.float32)
    for idx in range(3):
        vis_rgb[..., idx] = _stretch_channel(rgb[..., idx], valid_mask)
    vis_rgb[~valid_mask] = 0.0
    return vis_rgb


def _build_raw_rgb(b02, b03, b04, nodata_mask, reflectance_ceiling=0.60, gamma=1.0):
    rgb = to_reflectance(np.stack([b04, b03, b02], axis=-1))
    rgb = np.clip(rgb / float(reflectance_ceiling), 0.0, 1.0)
    if gamma != 1.0:
        rgb = np.power(rgb, 1.0 / float(gamma))
    rgb[np.asarray(nodata_mask, dtype=bool)] = 0.0
    return rgb.astype(np.float32)


def _infer_scene_cache_key(safe_path, profile):
    safe_path = Path(safe_path)
    scene_name = safe_path.name[:-5] if safe_path.name.upper().endswith(".SAFE") else safe_path.stem
    return f"{scene_name}_{profile['width']}x{profile['height']}"


def _load_remote_scl_clear_mask(asset_urls, profile):
    scl_data, _ = read_band_remote(
        asset_urls,
        "SCL",
        target_profile=profile,
        resampling=Resampling.nearest,
    )
    return build_scl_clear_mask(scl_data)


def _resolve_scene_dem_layers(
    safe_path,
    profile,
    dem_path=None,
    topography_config=None,
    datum_correction_config=None,
):
    slope_config = {**DEFAULT_SLOPE_LOGIT_CONFIG, **(topography_config or {})}
    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    needs_dem = bool(slope_config.get("enabled")) or bool(datum_config.get("enabled"))
    if not needs_dem:
        return {
            "dem_data": None,
            "dem_profile": None,
            "dem_path": None,
            "slope": None,
            "slope_degrees": None,
            "warning": None,
        }

    resolved_dem_path = dem_path
    if resolved_dem_path is not None and not Path(resolved_dem_path).exists():
        warnings.warn(
            f"Configured DEM path does not exist ({resolved_dem_path}); falling back to Copernicus DEM cache."
        )
        resolved_dem_path = None
    if resolved_dem_path is None:
        resolved_dem_path = fetch_copernicus_dem_for_profile(
            profile,
            cache_key=_infer_scene_cache_key(safe_path, profile),
        )

    if resolved_dem_path is None:
        warning_message = "DEM could not be resolved for slope-aware probability / tidal datum correction."
        warnings.warn(warning_message)
        return {
            "dem_data": None,
            "dem_profile": None,
            "dem_path": None,
            "slope": None,
            "slope_degrees": None,
            "warning": warning_message,
        }

    try:
        dem_data, dem_profile = load_dem_data(str(resolved_dem_path), target_profile=profile)
        pixel_size = estimate_profile_pixel_size(profile)
        slope = compute_slope_from_dem(dem_data, cell_size=pixel_size)
        slope_degrees = np.degrees(np.arctan(np.clip(slope, 0.0, None))).astype(np.float32)
        return {
            "dem_data": np.asarray(dem_data, dtype=np.float32),
            "dem_profile": dem_profile,
            "dem_path": str(resolved_dem_path),
            "slope": np.asarray(slope, dtype=np.float32),
            "slope_degrees": slope_degrees,
            "warning": None,
        }
    except Exception as exc:
        warning_message = f"Failed to load DEM layers from {resolved_dem_path}: {exc}"
        warnings.warn(warning_message)
        return {
            "dem_data": None,
            "dem_profile": None,
            "dem_path": str(resolved_dem_path),
            "slope": None,
            "slope_degrees": None,
            "warning": warning_message,
        }


def load_water_detection_scene(
    safe_path,
    geojson_aoi=None,
    crop_window=None,
    dem_path=None,
    topography_config=None,
    datum_correction_config=None,
    clear_mask_source="scl_or_qa",
):
    if clear_mask_source not in ("scl_or_qa", "spectral"):
        raise ValueError("clear_mask_source must be either 'scl_or_qa' or 'spectral'")

    source_profile = get_band_profile(safe_path, "B03")
    resolved_crop = crop_window
    if geojson_aoi is not None:
        resolved_crop = calculate_crop_window(geojson_aoi, source_profile)

    profile = _crop_profile(source_profile, resolved_crop)
    b02, b03, b04, nir, swir, profile = load_s2_bands(
        safe_path,
        target_profile=profile,
    )
    nodata_mask = (b02 == 0) & (b03 == 0)

    qa_clear_mask = None if clear_mask_source == "spectral" else load_clear_mask(safe_path, profile)
    clear_mask = build_clear_mask(b02, b03, b04, nir, swir, qa_clear_mask)
    clear_mask[nodata_mask] = False
    ndwi = compute_ndwi(b03, nir, mask=clear_mask)
    mndwi = compute_mndwi(b03, swir, mask=clear_mask)
    slope_config = {**DEFAULT_SLOPE_LOGIT_CONFIG, **(topography_config or {})}
    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    dem_layers = _resolve_scene_dem_layers(
        safe_path,
        profile,
        dem_path=dem_path,
        topography_config=slope_config,
        datum_correction_config=datum_config,
    )
    slope_penalty = compute_slope_logit_penalty(
        dem_layers["slope_degrees"],
        elevation=dem_layers["dem_data"],
        weight=slope_config.get("weight", DEFAULT_SLOPE_LOGIT_CONFIG["weight"]) if slope_config.get("enabled") else 0.0,
        slope_threshold_deg=slope_config.get("slope_threshold_deg", DEFAULT_SLOPE_LOGIT_CONFIG["slope_threshold_deg"]),
        elevation_threshold_m=slope_config.get("elevation_threshold_m", DEFAULT_SLOPE_LOGIT_CONFIG["elevation_threshold_m"]),
        max_penalty=slope_config.get("max_penalty", DEFAULT_SLOPE_LOGIT_CONFIG["max_penalty"]),
        slope_in_degrees=True,
    )
    prob_raw = compute_probability(
        mndwi,
        nir=nir,
        swir=swir,
    ).astype("float32")
    prob_raw[~clear_mask] = 0.0

    prob = compute_probability(
        mndwi,
        nir=nir,
        swir=swir,
        slope=dem_layers["slope_degrees"],
        elevation=dem_layers["dem_data"],
        slope_penalty_weight=slope_config.get("weight", DEFAULT_SLOPE_LOGIT_CONFIG["weight"]) if slope_config.get("enabled") else 0.0,
        slope_threshold_deg=slope_config.get("slope_threshold_deg", DEFAULT_SLOPE_LOGIT_CONFIG["slope_threshold_deg"]),
        elevation_threshold_m=slope_config.get("elevation_threshold_m", DEFAULT_SLOPE_LOGIT_CONFIG["elevation_threshold_m"]),
        max_slope_penalty=slope_config.get("max_penalty", DEFAULT_SLOPE_LOGIT_CONFIG["max_penalty"]),
        slope_in_degrees=True,
        precomputed_slope_penalty=slope_penalty,
    ).astype("float32")
    prob[~clear_mask] = 0.0

    land_mask = build_land_mask(b03, b04, nir, swir, clear_mask)
    land_mask_raw = land_mask.copy()
    land_mask_raw &= ~(prob_raw >= 0.5)
    land_mask &= ~(prob >= 0.5)
    clear_mask[nodata_mask] = False
    land_mask[nodata_mask] = False
    land_mask_raw[nodata_mask] = False
    ndwi[nodata_mask] = -1.0
    mndwi[nodata_mask] = -1.0
    prob_raw[nodata_mask] = 0.0
    prob[nodata_mask] = 0.0
    vis_rgb = _build_visual_rgb(b02, b03, b04, nodata_mask)
    raw_rgb = _build_raw_rgb(b02, b03, b04, nodata_mask)

    return {
        "b02": b02,
        "b03": b03,
        "b04": b04,
        "nir": nir,
        "swir": swir,
        "ndwi": ndwi,
        "mndwi": mndwi,
        "prob_raw": prob_raw,
        "prob": prob,
        "prob_raw_observed": prob_raw.copy(),
        "prob_observed": prob.copy(),
        "clear_mask": clear_mask,
        "land_mask_raw": land_mask_raw,
        "land_mask": land_mask,
        "nodata_mask": nodata_mask,
        "prob_inpainted": False,
        "dem_data": dem_layers["dem_data"],
        "dem_profile": dem_layers["dem_profile"],
        "dem_path": dem_layers["dem_path"],
        "slope": dem_layers["slope"],
        "slope_degrees": dem_layers["slope_degrees"],
        "slope_penalty": None if slope_penalty is None else np.asarray(slope_penalty, dtype=np.float32),
        "slope_penalty_applied": bool(
            slope_config.get("enabled")
            and slope_penalty is not None
            and np.any(np.asarray(slope_penalty) > 0.0)
        ),
        "slope_logit_config": slope_config,
        "datum_correction_config": datum_config,
        "topography_warning": dem_layers["warning"],
        "clear_mask_source": clear_mask_source,
        "profile": profile,
        "raw_rgb": raw_rgb,
        "vis_rgb": vis_rgb,
    }


def load_water_detection_scene_remote(
    asset_urls,
    scene_id="remote_scene",
    geojson_aoi=None,
    crop_window=None,
    dem_path=None,
    topography_config=None,
    datum_correction_config=None,
    clear_mask_source="scl_or_qa",
):
    """
    Load a water detection scene from remote COG asset URLs (STAC).
    This avoids downloading the full .SAFE product by reading only the
    required bands via HTTP range requests (rasterio /vsicurl/).

    Args:
        asset_urls: Dict mapping band name -> COG URL (from STAC item assets).
        scene_id: Identifier for the scene (e.g. STAC item ID).
        geojson_aoi: Optional GeoJSON Polygon for AOI cropping.
        crop_window: Optional pre-computed crop window (col, row, width, height).
        dem_path: Optional local DEM path.
        topography_config: Slope logit config dict.
        datum_correction_config: Tidal datum correction config dict.
        clear_mask_source: 'scl_or_qa' or 'spectral'.

    Returns:
        dict: Same structure as load_water_detection_scene().
    """
    if clear_mask_source not in ("scl_or_qa", "spectral"):
        raise ValueError("clear_mask_source must be either 'scl_or_qa' or 'spectral'")

    source_profile = get_band_profile_remote(asset_urls, "B03")
    resolved_crop = crop_window
    if geojson_aoi is not None:
        resolved_crop = calculate_crop_window(geojson_aoi, source_profile)

    profile = _crop_profile(source_profile, resolved_crop)
    b02, b03, b04, nir, swir, profile = load_s2_bands_remote(
        asset_urls,
        target_profile=profile,
    )
    nodata_mask = (b02 == 0) & (b03 == 0)

    # For remote scenes, we use spectral clear mask by default since
    # QA/SCL bands may not be available as COG assets
    qa_clear_mask = None
    if clear_mask_source == "scl_or_qa":
        try:
            qa_clear_mask = _load_remote_scl_clear_mask(asset_urls, profile)
        except (FileNotFoundError, Exception):
            qa_clear_mask = None

    clear_mask = build_clear_mask(b02, b03, b04, nir, swir, qa_clear_mask)
    clear_mask[nodata_mask] = False
    ndwi = compute_ndwi(b03, nir, mask=clear_mask)
    mndwi = compute_mndwi(b03, swir, mask=clear_mask)
    slope_config = {**DEFAULT_SLOPE_LOGIT_CONFIG, **(topography_config or {})}
    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}

    # DEM layers: use scene_id for cache key
    dem_layers = _resolve_scene_dem_layers(
        scene_id,
        profile,
        dem_path=dem_path,
        topography_config=slope_config,
        datum_correction_config=datum_config,
    )
    slope_penalty = compute_slope_logit_penalty(
        dem_layers["slope_degrees"],
        elevation=dem_layers["dem_data"],
        weight=slope_config.get("weight", DEFAULT_SLOPE_LOGIT_CONFIG["weight"]) if slope_config.get("enabled") else 0.0,
        slope_threshold_deg=slope_config.get("slope_threshold_deg", DEFAULT_SLOPE_LOGIT_CONFIG["slope_threshold_deg"]),
        elevation_threshold_m=slope_config.get("elevation_threshold_m", DEFAULT_SLOPE_LOGIT_CONFIG["elevation_threshold_m"]),
        max_penalty=slope_config.get("max_penalty", DEFAULT_SLOPE_LOGIT_CONFIG["max_penalty"]),
        slope_in_degrees=True,
    )
    prob_raw = compute_probability(
        mndwi,
        nir=nir,
        swir=swir,
    ).astype("float32")
    prob_raw[~clear_mask] = 0.0

    prob = compute_probability(
        mndwi,
        nir=nir,
        swir=swir,
        slope=dem_layers["slope_degrees"],
        elevation=dem_layers["dem_data"],
        slope_penalty_weight=slope_config.get("weight", DEFAULT_SLOPE_LOGIT_CONFIG["weight"]) if slope_config.get("enabled") else 0.0,
        slope_threshold_deg=slope_config.get("slope_threshold_deg", DEFAULT_SLOPE_LOGIT_CONFIG["slope_threshold_deg"]),
        elevation_threshold_m=slope_config.get("elevation_threshold_m", DEFAULT_SLOPE_LOGIT_CONFIG["elevation_threshold_m"]),
        max_slope_penalty=slope_config.get("max_penalty", DEFAULT_SLOPE_LOGIT_CONFIG["max_penalty"]),
        slope_in_degrees=True,
        precomputed_slope_penalty=slope_penalty,
    ).astype("float32")
    prob[~clear_mask] = 0.0

    land_mask = build_land_mask(b03, b04, nir, swir, clear_mask)
    land_mask_raw = land_mask.copy()
    land_mask_raw &= ~(prob_raw >= 0.5)
    land_mask &= ~(prob >= 0.5)
    clear_mask[nodata_mask] = False
    land_mask[nodata_mask] = False
    land_mask_raw[nodata_mask] = False
    ndwi[nodata_mask] = -1.0
    mndwi[nodata_mask] = -1.0
    prob_raw[nodata_mask] = 0.0
    prob[nodata_mask] = 0.0
    vis_rgb = _build_visual_rgb(b02, b03, b04, nodata_mask)
    raw_rgb = _build_raw_rgb(b02, b03, b04, nodata_mask)

    return {
        "b02": b02,
        "b03": b03,
        "b04": b04,
        "nir": nir,
        "swir": swir,
        "ndwi": ndwi,
        "mndwi": mndwi,
        "prob_raw": prob_raw,
        "prob": prob,
        "prob_raw_observed": prob_raw.copy(),
        "prob_observed": prob.copy(),
        "clear_mask": clear_mask,
        "land_mask_raw": land_mask_raw,
        "land_mask": land_mask,
        "nodata_mask": nodata_mask,
        "prob_inpainted": False,
        "dem_data": dem_layers["dem_data"],
        "dem_profile": dem_layers["dem_profile"],
        "dem_path": dem_layers["dem_path"],
        "slope": dem_layers["slope"],
        "slope_degrees": dem_layers["slope_degrees"],
        "slope_penalty": None if slope_penalty is None else np.asarray(slope_penalty, dtype=np.float32),
        "slope_penalty_applied": bool(
            slope_config.get("enabled")
            and slope_penalty is not None
            and np.any(np.asarray(slope_penalty) > 0.0)
        ),
        "slope_logit_config": slope_config,
        "datum_correction_config": datum_config,
        "topography_warning": dem_layers["warning"],
        "clear_mask_source": clear_mask_source,
        "profile": profile,
        "raw_rgb": raw_rgb,
        "vis_rgb": vis_rgb,
        "_remote": True,
        "_asset_urls": asset_urls,
    }
