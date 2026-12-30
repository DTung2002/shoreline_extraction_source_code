"""Reproducible synthetic validation for cloud-gap shoreline processing.

The benchmark deliberately separates three questions:

* can the geometric pipeline reconnect a masked shoreline;
* does water-level normalization reduce a known cross-shore offset; and
* how sensitive is the displacement model to slope and water-level inputs.

The default scene has an analytic shoreline, so its reference is known exactly.
An optional NPZ loader is provided for a clean Sentinel-2 scene, but that mode is
labelled as a clean-scene proxy unless an independent surveyed line is supplied.
Synthetic results are algorithmic validation and must not be reported as field
accuracy or proof of real-world shoreline change.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable

import numpy as np
from scipy.ndimage import gaussian_filter
from shapely.geometry import GeometryCollection, LineString, MultiLineString, MultiPoint, Point
from shapely.ops import unary_union
from skimage import draw

from src.evaluation.multi_baseline import build_multi_baseline_results
from src.postprocess.tidal_datum_correction import apply_tidal_level_normalization
from src.preprocessing.masking import inpaint_cloudy_water_score
from src.water_detection.orchestrator import (
    _apply_temporal_reference_guide,
    _normalize_reference_result_to_target_tide,
)
from src.water_detection.workflows import run_awei_water_detection


@dataclass(frozen=True)
class SyntheticScene:
    """Container for one clean target/reference pair and its known shoreline."""

    target: dict
    reference: dict
    truth_shoreline: np.ndarray
    pixel_size_m: float
    reference_tide_m: float
    target_tide_m: float
    truth_source: str = "analytic_ground_truth"


def _profile(height: int, width: int, pixel_size_m: float) -> dict:
    from rasterio.transform import Affine

    return {
        "driver": "GTiff",
        "height": int(height),
        "width": int(width),
        "count": 1,
        "dtype": "float32",
        "crs": "EPSG:32648",
        "transform": Affine(float(pixel_size_m), 0.0, 0.0, 0.0, -float(pixel_size_m), 0.0),
    }


def _line_from_coords(coords: np.ndarray) -> LineString:
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 2:
        raise ValueError("A shoreline must contain at least two x/y coordinates.")
    return LineString(coords.tolist())


def _spectral_fields(water_mask: np.ndarray, rng: np.random.Generator) -> dict:
    """Create simple water/land spectra for the internal baseline comparators."""

    water = np.asarray(water_mask, dtype=bool)
    shape = water.shape

    def field(water_value: float, land_value: float, noise: float = 0.002):
        values = np.where(water, water_value, land_value).astype(np.float32)
        return values + rng.normal(0.0, noise, size=shape).astype(np.float32)

    return {
        "b02": field(0.035, 0.12),
        "b03": field(0.085, 0.21),
        "b04": field(0.035, 0.18),
        "nir": field(0.030, 0.31),
        "swir": field(0.020, 0.29),
        "swir2": field(0.020, 0.30),
        "ndwi": field(0.46, -0.21),
        "mndwi": field(0.62, -0.16),
        "awei_observed": np.where(water, 1.0, -1.0).astype(np.float32),
    }


def _make_scene_inputs(
    shoreline_y: np.ndarray,
    *,
    width: int,
    height: int,
    pixel_size_m: float,
    rng: np.random.Generator,
    tide_level_m: float,
) -> dict:
    rows, cols = np.indices((height, width), dtype=np.float32)
    water_mask = rows < shoreline_y[None, :]
    transition_px = 1.1
    score_argument = np.clip((rows - shoreline_y[None, :]) / transition_px, -60.0, 60.0)
    score = 1.0 / (1.0 + np.exp(score_argument))
    score += rng.normal(0.0, 0.008, size=score.shape).astype(np.float32)
    score = np.clip(score, 0.0, 1.0).astype(np.float32)

    # A planar foreshore with the requested analytic slope.  The x-dependent
    # shoreline adds realistic curvature while retaining a known elevation.
    beach_slope = 0.02
    dem = ((rows - shoreline_y[None, :]) * pixel_size_m * beach_slope).astype(np.float32)
    spectral = _spectral_fields(water_mask, rng)
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    rgb[water_mask] = (38, 125, 170)
    rgb[~water_mask] = (214, 178, 130)

    scene = {
        "scene_id": "synthetic_scene",
        "water_score": score,
        "water_score_observed": score.copy(),
        "clear_mask": np.ones((height, width), dtype=bool),
        "nodata_mask": np.zeros((height, width), dtype=bool),
        "land_mask": ~water_mask,
        "dem_data": dem,
        "dem_profile": _profile(height, width, pixel_size_m),
        "profile": _profile(height, width, pixel_size_m),
        "vis_rgb": rgb,
        "raw_rgb": rgb,
        "water_index_name": "AWEI_sh",
        "water_index_threshold": 0.0,
        "tide_level_m": float(tide_level_m),
    }
    scene.update(spectral)
    return scene


def make_synthetic_scene(
    *,
    height: int = 240,
    width: int = 640,
    pixel_size_m: float = 10.0,
    reference_tide_m: float = 0.40,
    target_tide_m: float = 0.0,
    seed: int = 20260302,
) -> SyntheticScene:
    """Create a clean target/reference pair with an analytic shoreline.

    The reference waterline is displaced by ``delta_z / 0.02`` metres in the
    landward direction.  This gives the benchmark a known answer for the
    water-level normalization ablation.
    """

    if height < 80 or width < 160:
        raise ValueError("Synthetic scene must be at least 80x160 pixels.")
    rng = np.random.default_rng(seed)
    x_full = np.arange(width, dtype=np.float32)
    target_y_full = (
        height * 0.40
        + 8.0 * np.sin(x_full / 46.0)
        + 3.5 * np.sin(x_full / 13.0)
        + 0.018 * (x_full - width / 2.0)
    ).astype(np.float32)
    reference_y_full = target_y_full + (
        (float(reference_tide_m) - float(target_tide_m)) / 0.02 / float(pixel_size_m)
    )

    target = _make_scene_inputs(
        target_y_full,
        width=width,
        height=height,
        pixel_size_m=pixel_size_m,
        rng=rng,
        tide_level_m=target_tide_m,
    )
    reference = _make_scene_inputs(
        reference_y_full,
        width=width,
        height=height,
        pixel_size_m=pixel_size_m,
        rng=np.random.default_rng(seed + 1),
        tide_level_m=reference_tide_m,
    )
    truth = np.column_stack([x_full[6:-6], target_y_full[6:-6]]).astype(np.float32)
    return SyntheticScene(
        target=target,
        reference=reference,
        truth_shoreline=truth,
        pixel_size_m=float(pixel_size_m),
        reference_tide_m=float(reference_tide_m),
        target_tide_m=float(target_tide_m),
    )


def load_clear_scene_npz(
    path,
    *,
    pixel_size_m: float = 10.0,
    reference_tide_m: float = 0.0,
    target_tide_m: float = 0.0,
) -> SyntheticScene:
    """Load a clean scene exported as NPZ for masked replay.

    Required key: ``water_score``. Optional keys mirror the normal scene-input
    dictionary. ``truth_shoreline`` may contain Nx2 pixel coordinates; otherwise
    the clear AWEI contour is used as a *clean-scene proxy*, not an independent
    reference. ``reference_water_score`` can be supplied to make the temporal
    guide distinct from the target clean scene.
    """

    path = str(path)
    with np.load(path, allow_pickle=False) as data:
        if "water_score" not in data:
            raise ValueError("Scene NPZ must contain a `water_score` array.")
        water_score = np.asarray(data["water_score"], dtype=np.float32)
        if water_score.ndim != 2:
            raise ValueError("`water_score` must be a two-dimensional array.")
        height, width = water_score.shape
        arrays = {key: np.asarray(data[key]) for key in data.files}

    rng = np.random.default_rng(20260302)
    water_mask = water_score >= 0.5
    spectral = _spectral_fields(water_mask, rng)
    profile = _profile(height, width, pixel_size_m)
    base = {
        "scene_id": "clean_scene_npz",
        "water_score": water_score,
        "water_score_observed": water_score.copy(),
        "clear_mask": np.ones((height, width), dtype=bool),
        "nodata_mask": np.zeros((height, width), dtype=bool),
        "land_mask": ~water_mask,
        "dem_data": arrays.get("dem_data"),
        "dem_profile": profile,
        "profile": profile,
        "vis_rgb": arrays.get("vis_rgb", np.zeros((height, width, 3), dtype=np.uint8)),
        "raw_rgb": arrays.get("raw_rgb", np.zeros((height, width, 3), dtype=np.uint8)),
        "water_index_name": "AWEI_sh",
        "water_index_threshold": 0.0,
        "tide_level_m": float(target_tide_m),
    }
    for key in ("clear_mask", "nodata_mask", "land_mask", "dem_data", "vis_rgb", "raw_rgb"):
        if key in arrays:
            base[key] = arrays[key]
    base.update({key: arrays.get(key, value) for key, value in spectral.items()})

    reference = dict(base)
    reference["scene_id"] = "clean_scene_npz_reference"
    reference["tide_level_m"] = float(reference_tide_m)
    if "reference_water_score" in arrays:
        reference["water_score"] = np.asarray(arrays["reference_water_score"], dtype=np.float32)
        reference["water_score_observed"] = reference["water_score"].copy()
        reference["land_mask"] = ~(reference["water_score"] >= 0.5)
        reference.update(_spectral_fields(reference["water_score"] >= 0.5, np.random.default_rng(20260303)))

    truth = arrays.get("truth_shoreline")
    truth_source = "clean_scene_proxy_from_npz"
    if truth is None:
        clear_result = run_awei_water_detection(base, upsample=1, exclude_masked_vertices=False)
        lines = [np.asarray(item, dtype=np.float32) for item in clear_result.get("shorelines", [])]
        if not lines:
            raise ValueError("NPZ does not contain truth_shoreline and its clear AWEI result is empty.")
        truth = max(lines, key=len)
    else:
        truth_source = "supplied_npz_shoreline_proxy"
    truth = np.asarray(truth, dtype=np.float32)
    if truth.ndim != 2 or truth.shape[1] != 2 or truth.shape[0] < 2:
        raise ValueError("`truth_shoreline` must be an Nx2 array with N>=2.")
    return SyntheticScene(
        target=base,
        reference=reference,
        truth_shoreline=truth,
        pixel_size_m=float(pixel_size_m),
        reference_tide_m=float(reference_tide_m),
        target_tide_m=float(target_tide_m),
        truth_source=truth_source,
    )


def _read_geojson_pixel_shoreline(path, profile) -> np.ndarray:
    """Read the longest projected GeoJSON line and convert it to pixel xy."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    features = [payload] if payload.get("type") == "Feature" else payload.get("features", [])
    lines = []
    inverse = ~profile["transform"]
    for feature in features:
        geometry = feature.get("geometry") or {}
        coordinate_sets = []
        if geometry.get("type") == "LineString":
            coordinate_sets = [geometry.get("coordinates", [])]
        elif geometry.get("type") == "MultiLineString":
            coordinate_sets = geometry.get("coordinates", [])
        for coordinates in coordinate_sets:
            pixels = []
            for point in coordinates:
                if len(point) < 2:
                    continue
                col, row = inverse * (float(point[0]), float(point[1]))
                pixels.append([col, row])
            if len(pixels) >= 2:
                lines.append(np.asarray(pixels, dtype=np.float32))
    if not lines:
        raise ValueError(f"GeoJSON contains no usable LineString: {path}")
    return max(lines, key=lambda line: len(line))


def _vertically_shift_score(score: np.ndarray, shift_px: float) -> np.ndarray:
    """Shift a score field while retaining sub-pixel waterline geometry."""

    score = np.asarray(score, dtype=np.float32)
    if abs(float(shift_px)) <= 1e-9:
        return score.copy()
    rows = np.arange(score.shape[0], dtype=np.float32)
    shifted = np.empty_like(score)
    for col in range(score.shape[1]):
        shifted[:, col] = np.interp(
            rows - float(shift_px),
            rows,
            score[:, col],
            left=float(score[0, col]),
            right=float(score[-1, col]),
        )
    return shifted


def load_clear_scene_from_pipeline_output(
    output_root,
    *,
    truth_geojson=None,
    pixel_size_m: float | None = None,
    reference_tide_m: float = 0.40,
    target_tide_m: float = 0.0,
    beach_slope_percent: float = 2.0,
    min_native_clear_fraction: float = 0.95,
    allow_native_mask_repair: bool = False,
) -> SyntheticScene:
    """Replay a pipeline scene as a clean-scene synthetic benchmark input.

    The pipeline output stores observed scores with its native cloud mask. For
    artificial-cloud replay, those native gaps are filled from the nearest
    valid pixel and the clean mask is then reset to all-clear. This is explicit
    in ``truth_source`` and the returned metadata; it is a clean-scene proxy,
    not a claim that masked pixels are field-observed.
    """

    import rasterio

    root = Path(output_root)
    raster_root = root / "postprocessing" / "raster"
    score_path = raster_root / "water_score.tif"
    if not score_path.exists():
        raise FileNotFoundError(f"Pipeline output has no water_score.tif: {score_path}")
    with rasterio.open(score_path) as source:
        observed_score = source.read(1).astype(np.float32)
        profile = source.profile.copy()
    clear_path = raster_root / "clear_mask.tif"
    if clear_path.exists():
        with rasterio.open(clear_path) as source:
            native_clear = source.read(1).astype(bool)
    else:
        native_clear = np.ones_like(observed_score, dtype=bool)
    nodata_path = raster_root / "nodata_mask.tif"
    if nodata_path.exists():
        with rasterio.open(nodata_path) as source:
            native_nodata = source.read(1).astype(bool)
    else:
        native_nodata = np.zeros_like(observed_score, dtype=bool)
    native_valid = native_clear & (~native_nodata) & np.isfinite(observed_score)
    native_fraction = float(np.mean(native_valid))
    if native_fraction < float(min_native_clear_fraction) and not allow_native_mask_repair:
        raise ValueError(
            f"Native clear fraction is {native_fraction:.3f}, below {min_native_clear_fraction:.3f}. "
            "Use a genuinely clear export or pass allow_native_mask_repair=True and report it as a proxy."
        )
    if not np.any(native_valid):
        raise ValueError("Pipeline output has no valid native pixels for clean-scene replay.")
    clean_score = inpaint_cloudy_water_score(observed_score, native_valid)
    clean_score = np.clip(clean_score, 0.0, 1.0).astype(np.float32)
    height, width = clean_score.shape
    inferred_pixel_size = abs(float(profile["transform"].a))
    resolved_pixel_size = float(pixel_size_m or inferred_pixel_size)
    water_mask = clean_score >= 0.5
    arrays = _spectral_fields(water_mask, np.random.default_rng(20260302))
    dem_path = raster_root / "dem.tif"
    dem = None
    if dem_path.exists():
        with rasterio.open(dem_path) as source:
            dem = source.read(1).astype(np.float32)
    base = {
        "scene_id": "pipeline_clean_scene_proxy",
        "water_score": clean_score,
        "water_score_observed": clean_score.copy(),
        "clear_mask": np.ones((height, width), dtype=bool),
        "nodata_mask": np.zeros((height, width), dtype=bool),
        "land_mask": ~water_mask,
        "dem_data": dem,
        "dem_profile": profile,
        "profile": profile,
        "vis_rgb": np.zeros((height, width, 3), dtype=np.uint8),
        "raw_rgb": np.zeros((height, width, 3), dtype=np.uint8),
        "water_index_name": "AWEI_sh",
        "water_index_threshold": 0.0,
        "tide_level_m": float(target_tide_m),
        "native_clear_fraction": native_fraction,
        "native_mask_repaired": bool(not np.all(native_valid)),
    }
    base.update(arrays)
    base["water_score"] = clean_score
    base["water_score_observed"] = clean_score.copy()
    base["tide_level_m"] = float(target_tide_m)

    shift_px = (float(reference_tide_m) - float(target_tide_m)) / (float(beach_slope_percent) / 100.0) / resolved_pixel_size
    reference_score = _vertically_shift_score(clean_score, shift_px)
    reference_mask = reference_score >= 0.5
    reference = dict(base)
    reference.update(_spectral_fields(reference_mask, np.random.default_rng(20260303)))
    reference.update(
        {
            "scene_id": "pipeline_clean_scene_proxy_reference",
            "water_score": reference_score,
            "water_score_observed": reference_score.copy(),
            "land_mask": ~reference_mask,
            "tide_level_m": float(reference_tide_m),
        }
    )

    if truth_geojson:
        truth = _read_geojson_pixel_shoreline(truth_geojson, profile)
        truth_source = "pipeline_clean_scene_shoreline_proxy"
    else:
        clear_result = run_awei_water_detection(base, upsample=1, exclude_masked_vertices=False)
        lines = [np.asarray(item, dtype=np.float32) for item in clear_result.get("shorelines", [])]
        if not lines:
            raise ValueError("Pipeline clean-scene proxy produced no shoreline for truth.")
        truth = max(lines, key=len)
        truth_source = "pipeline_clean_scene_AWEI_proxy"
    scene_id = "pipeline_clean_scene_proxy"
    manifest_path = root / "postprocessing" / "json" / "run_manifest.json"
    if manifest_path.exists():
        try:
            scene_id = str((json.loads(manifest_path.read_text(encoding="utf-8")).get("target") or {}).get("scene_id") or scene_id)
        except json.JSONDecodeError:
            pass
    base["scene_id"] = scene_id
    return SyntheticScene(
        target=base,
        reference=reference,
        truth_shoreline=np.asarray(truth, dtype=np.float32),
        pixel_size_m=resolved_pixel_size,
        reference_tide_m=float(reference_tide_m),
        target_tide_m=float(target_tide_m),
        truth_source=f"{truth_source}; native_clear_fraction={native_fraction:.3f}; native_mask_repair={bool(not np.all(native_valid))}",
    )


def _mask_intersects_line(mask: np.ndarray, line: np.ndarray) -> bool:
    mask = np.asarray(mask, dtype=bool)
    coords = np.asarray(line, dtype=np.float32)
    cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, mask.shape[1] - 1)
    rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, mask.shape[0] - 1)
    return bool(np.any(mask[rows, cols]))


def make_cloud_masks(
    shape: tuple[int, int],
    shoreline: np.ndarray,
    *,
    repeats: int = 3,
    seed: int = 20260302,
) -> list[dict]:
    """Create block, coastal-band, and scattered synthetic cloud masks."""

    height, width = int(shape[0]), int(shape[1])
    if repeats < 1:
        raise ValueError("repeats must be >= 1")
    line = np.asarray(shoreline, dtype=np.float32)
    rng = np.random.default_rng(seed)
    masks = []
    for repeat in range(repeats):
        # Large compact cloud blocks.
        block = np.zeros((height, width), dtype=bool)
        bw = int(width * (0.16 + 0.03 * (repeat % 3)))
        bh = int(height * (0.20 + 0.02 * (repeat % 2)))
        x0 = int(width * (0.18 + 0.18 * repeat / max(repeats, 1)))
        y0 = int(np.clip(np.median(line[:, 1]) - bh * 0.45 + repeat * 5, 8, height - bh - 8))
        block[y0:y0 + bh, x0:min(width, x0 + bw)] = True
        if not _mask_intersects_line(block, line):
            mid = line[len(line) // 2].astype(int)
            y1 = max(2, min(height - bh - 2, int(mid[1] - bh // 2)))
            x1 = max(2, min(width - bw - 2, int(mid[0] - bw // 2)))
            block[y1:y1 + bh, x1:x1 + bw] = True
        masks.append({"mask_id": f"block_{repeat:02d}", "mask_type": "block", "mask": block})

        # A cloud band follows the shoreline for a finite alongshore interval.
        band = np.zeros((height, width), dtype=bool)
        start = int(width * (0.10 + 0.07 * repeat))
        end = int(width * (0.58 + 0.06 * repeat))
        band_half_width = int(height * (0.055 + 0.008 * (repeat % 2)))
        for x_value in range(max(1, start), min(width - 1, end)):
            y_value = int(round(float(line[np.argmin(np.abs(line[:, 0] - x_value)), 1])))
            r0 = max(0, y_value - band_half_width)
            r1 = min(height, y_value + band_half_width + 1)
            band[r0:r1, x_value] = True
        band = gaussian_filter(band.astype(np.float32), sigma=(1.5, 3.0)) > 0.18
        masks.append({"mask_id": f"coastal_band_{repeat:02d}", "mask_type": "coastal_band", "mask": band})

        # Scattered clouds include small random disks plus guaranteed shoreline hits.
        scattered = np.zeros((height, width), dtype=bool)
        for _ in range(14 + repeat * 3):
            x_value = int(rng.integers(8, width - 8))
            y_value = int(rng.integers(8, height - 8))
            radius_y = int(rng.integers(max(4, height // 45), max(7, height // 18)))
            radius_x = int(rng.integers(max(5, width // 90), max(10, width // 35)))
            rr, cc = draw.ellipse(y_value, x_value, radius_y, radius_x, shape=scattered.shape)
            scattered[rr, cc] = True
        for fraction in (0.26 + 0.04 * repeat, 0.52 + 0.03 * repeat, 0.78 - 0.02 * repeat):
            x_value = int(np.clip(width * fraction, 4, width - 5))
            point = line[np.argmin(np.abs(line[:, 0] - x_value))]
            rr, cc = draw.ellipse(
                int(point[1]), int(point[0]), max(5, height // 32), max(7, width // 70), shape=scattered.shape
            )
            scattered[rr, cc] = True
        masks.append({"mask_id": f"scattered_{repeat:02d}", "mask_type": "scattered", "mask": scattered})

    for item in masks:
        item["cloud_fraction"] = float(np.mean(item["mask"]))
        item["shoreline_intersects"] = _mask_intersects_line(item["mask"], line)
    return masks


def _masked_scene(scene: dict, cloud_mask: np.ndarray) -> dict:
    updated = dict(scene)
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    updated["clear_mask"] = ~cloud_mask
    updated["water_score_observed"] = np.asarray(scene["water_score"], dtype=np.float32).copy()
    updated["nodata_mask"] = np.asarray(scene.get("nodata_mask", np.zeros_like(cloud_mask)), dtype=bool).copy()
    return updated


def _reference_metadata(reference_tide_m: float, target_tide_m: float) -> dict:
    return {
        "scene_id": "synthetic_reference",
        "tide_level_m": float(reference_tide_m),
        "target_tide_level_m": float(target_tide_m),
        "tide_valid": True,
        "target_tide_valid": True,
        "tide_method": "synthetic_known_level",
        "tide_source": "synthetic_known_level",
        "target_tide_source": "synthetic_known_level",
        "tide_reference_datum": "synthetic_local_datum",
        "target_tide_reference_datum": "synthetic_local_datum",
        "source_quality": "known",
        "target_tide_source_quality": "known",
    }


def _run_ablation(scene: SyntheticScene, cloud_mask: np.ndarray) -> dict[str, dict]:
    target = _masked_scene(scene.target, cloud_mask)
    reference = dict(scene.reference)
    reference["clear_mask"] = np.ones_like(cloud_mask, dtype=bool)
    reference["nodata_mask"] = np.zeros_like(cloud_mask, dtype=bool)

    awei_only = run_awei_water_detection(target, upsample=1, exclude_masked_vertices=True)
    reference_result = run_awei_water_detection(reference, upsample=1, exclude_masked_vertices=False)
    metadata = _reference_metadata(scene.reference_tide_m, scene.target_tide_m)
    guide_kwargs = {
        "target_method": "awei",
        "metadata_key": "synthetic_temporal_reference_guide",
        "max_endpoint_distance_m": 1200.0,
        "max_bridge_length_m": 4200.0,
        "min_cloud_bridge_ratio": 0.02,
        "supplement_min_points": 8,
        "missing_distance_px": 10.0,
        "allow_clear_supplement": False,
        "cloud_influence_buffer_px": 8,
        "post_supplement_max_bridge_length_m": 4200.0,
        "post_supplement_min_cloud_ratio": 0.02,
        "max_reference_tide_delta_m": 10.0,
    }

    no_tide_results = _apply_temporal_reference_guide(
        {"awei": awei_only},
        target,
        reference_result,
        reference_metadata=metadata,
        datum_correction_config={"enabled": False, "reference_tide_normalization_enabled": False},
        **guide_kwargs,
    )
    no_tide = no_tide_results.get("awei", awei_only)

    full_results = _apply_temporal_reference_guide(
        {"awei": awei_only},
        target,
        reference_result,
        reference_metadata=metadata,
        datum_correction_config={
            "enabled": False,
            "reference_tide_normalization_enabled": True,
            "min_slope_percent": 0.5,
            "max_shift_m": 250.0,
            "max_reference_elevation_m": 20.0,
            "shift_smoothing_sigma_vertices": 0.0,
            "robust_slope_window_px": 0,
        },
        **guide_kwargs,
    )
    full = full_results.get("awei", awei_only)
    full = dict(full)
    full["postprocess"] = dict(full.get("postprocess") or {})
    full["postprocess"]["synthetic_full_pipeline"] = {
        "reference_normalization": "reference_to_target_water_level",
        "final_common_datum_correction": "not applied; truth is target water level",
    }
    return {
        "awei_sh_only": awei_only,
        "reference_no_tide": no_tide,
        "full_reference_tide_normalized": full,
    }


def _as_line_geometries(prediction) -> list[LineString]:
    if prediction is None:
        return []
    if isinstance(prediction, (LineString, MultiLineString)):
        geometry = prediction
        if isinstance(geometry, LineString):
            return [geometry] if geometry.length > 0 else []
        return [item for item in geometry.geoms if item.length > 0]
    if isinstance(prediction, dict):
        prediction = prediction.get("shorelines", [])
    if isinstance(prediction, np.ndarray) and prediction.ndim == 2:
        prediction = [prediction]
    lines = []
    for segment in prediction if prediction is not None else []:
        if isinstance(segment, LineString):
            if segment.length > 0:
                lines.append(segment)
            continue
        arr = np.asarray(segment, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[0] >= 2:
            line = LineString(arr.tolist())
            if line.length > 0:
                lines.append(line)
    return lines


def _intersection_points(geometry) -> list[Point]:
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, Point):
        return [geometry]
    if isinstance(geometry, MultiPoint):
        return list(geometry.geoms)
    if isinstance(geometry, (LineString, MultiLineString)):
        lines = [geometry] if isinstance(geometry, LineString) else list(geometry.geoms)
        points = []
        for line in lines:
            if len(line.coords) >= 2:
                points.extend([Point(line.coords[0]), Point(line.coords[-1]), line.centroid])
        return points
    if isinstance(geometry, GeometryCollection):
        points = []
        for item in geometry.geoms:
            points.extend(_intersection_points(item))
        return points
    return []


def cross_shore_offsets(
    prediction,
    reference,
    *,
    pixel_size_m: float = 1.0,
    spacing_px: float = 8.0,
    half_length_px: float = 100.0,
) -> np.ndarray:
    """Return signed predicted-minus-reference offsets on reference transects."""

    reference_line = max(_as_line_geometries(reference), key=lambda item: item.length, default=None)
    predicted_lines = _as_line_geometries(prediction)
    if reference_line is None or not predicted_lines:
        return np.asarray([], dtype=np.float64)
    predicted = unary_union(predicted_lines)
    offsets = []
    for distance in np.arange(0.0, reference_line.length + 1e-6, max(float(spacing_px), 1e-3)):
        point = reference_line.interpolate(float(distance))
        before = reference_line.interpolate(max(0.0, float(distance) - 1.0))
        after = reference_line.interpolate(min(reference_line.length, float(distance) + 1.0))
        tangent = np.asarray([after.x - before.x, after.y - before.y], dtype=np.float64)
        norm = float(np.linalg.norm(tangent))
        if norm <= 1e-9:
            continue
        tangent /= norm
        normal = np.asarray([-tangent[1], tangent[0]], dtype=np.float64)
        start = np.asarray([point.x, point.y]) - normal * float(half_length_px)
        end = np.asarray([point.x, point.y]) + normal * float(half_length_px)
        transect = LineString([start.tolist(), end.tolist()])
        candidates = _intersection_points(transect.intersection(predicted))
        if not candidates:
            continue
        candidate = min(candidates, key=lambda item: item.distance(point))
        displacement = np.asarray([candidate.x - point.x, candidate.y - point.y], dtype=np.float64)
        offsets.append(float(np.dot(displacement, normal) * float(pixel_size_m)))
    return np.asarray(offsets, dtype=np.float64)


def _empty_accuracy() -> dict:
    return {
        "N": 0,
        "transect_count": 0,
        "coverage_pct": 0.0,
        "Bias_m": np.nan,
        "MAE_m": np.nan,
        "RMSE_m": np.nan,
        "P95_m": np.nan,
        "Std_Error_m": np.nan,
        "Median_Abs_Error_m": np.nan,
        "Cross_Shore_Offset_Mean_m": np.nan,
        "Cross_Shore_Offset_P95_Abs_m": np.nan,
        "Within_10m_pct": 0.0,
        "Within_20m_pct": 0.0,
        "Within_30m_pct": 0.0,
    }


def evaluate_shoreline_prediction(
    prediction,
    reference,
    *,
    pixel_size_m: float = 1.0,
    spacing_px: float = 8.0,
    half_length_px: float = 100.0,
) -> dict:
    """Evaluate a shoreline with fixed reference transects and continuity metrics."""

    reference_lines = _as_line_geometries(reference)
    predicted_lines = _as_line_geometries(prediction)
    ref_line = max(reference_lines, key=lambda item: item.length, default=None)
    offsets = cross_shore_offsets(
        predicted_lines,
        ref_line,
        pixel_size_m=pixel_size_m,
        spacing_px=spacing_px,
        half_length_px=half_length_px,
    )
    reference_transect_count = int(np.floor(ref_line.length / max(float(spacing_px), 1e-3)) + 1) if ref_line else 0
    accuracy = _empty_accuracy()
    accuracy["transect_count"] = reference_transect_count
    accuracy["N"] = int(offsets.size)
    accuracy["coverage_pct"] = float(100.0 * offsets.size / max(reference_transect_count, 1))
    if offsets.size:
        accuracy.update(
            {
                "Bias_m": float(np.mean(offsets)),
                "MAE_m": float(np.mean(np.abs(offsets))),
                "RMSE_m": float(np.sqrt(np.mean(offsets**2))),
                "P95_m": float(np.percentile(np.abs(offsets), 95)),
                "Std_Error_m": float(np.std(offsets)),
                "Median_Abs_Error_m": float(np.median(np.abs(offsets))),
                "Cross_Shore_Offset_Mean_m": float(np.mean(offsets)),
                "Cross_Shore_Offset_P95_Abs_m": float(np.percentile(np.abs(offsets), 95)),
                "Within_10m_pct": float(np.mean(np.abs(offsets) <= 10.0) * 100.0),
                "Within_20m_pct": float(np.mean(np.abs(offsets) <= 20.0) * 100.0),
                "Within_30m_pct": float(np.mean(np.abs(offsets) <= 30.0) * 100.0),
            }
        )

    total_length = float(sum(item.length for item in predicted_lines) * float(pixel_size_m))
    longest = float(max((item.length for item in predicted_lines), default=0.0) * float(pixel_size_m))
    segment_count = len(predicted_lines)
    reference_segment_count = len(reference_lines)
    accuracy.update(
        {
            "segment_count": int(segment_count),
            "reference_segment_count": int(reference_segment_count),
            "delta_K": int(segment_count - reference_segment_count),
            "total_length_m": total_length,
            "longest_segment_m": longest,
            "continuity_pct": float(100.0 * longest / total_length) if total_length else 0.0,
            "cross_shore_sign_convention": "positive along reference right-hand normal",
        }
    )
    return accuracy


def _roundable(value):
    if isinstance(value, (np.floating, float)) and not np.isfinite(value):
        return None
    if isinstance(value, np.generic):
        return value.item()
    return value


def run_synthetic_benchmark(
    scene: SyntheticScene | None = None,
    *,
    repeats: int = 3,
    seed: int = 20260302,
    include_baselines: bool = True,
) -> dict:
    """Run the cloud-mask benchmark and the internal spectral baselines."""

    scene = scene or make_synthetic_scene(seed=seed)
    masks = make_cloud_masks(scene.target["water_score"].shape, scene.truth_shoreline, repeats=repeats, seed=seed)
    rows = []
    baseline_rows = []
    for mask_item in masks:
        mask = mask_item["mask"]
        ablations = _run_ablation(scene, mask)
        for scenario, result in ablations.items():
            metrics = evaluate_shoreline_prediction(
                result,
                scene.truth_shoreline,
                pixel_size_m=scene.pixel_size_m,
            )
            rows.append(
                {
                    "mask_id": mask_item["mask_id"],
                    "mask_type": mask_item["mask_type"],
                    "cloud_fraction": mask_item["cloud_fraction"],
                    "scenario": scenario,
                    "truth_source": scene.truth_source,
                    **{key: _roundable(value) for key, value in metrics.items()},
                    "guide_applied": bool(
                        ((result.get("postprocess") or {}).get("synthetic_temporal_reference_guide") or {}).get("applied", False)
                    ),
                    "reference_tide_normalization_applied": bool(
                        (
                            ((result.get("postprocess") or {}).get("synthetic_temporal_reference_guide") or {})
                            .get("reference_tide_normalization", {})
                            .get("applied", False)
                        )
                    ),
                }
            )

        if include_baselines:
            target = _masked_scene(scene.target, mask)
            for item in build_multi_baseline_results(target):
                metrics = evaluate_shoreline_prediction(
                    item.result,
                    scene.truth_shoreline,
                    pixel_size_m=scene.pixel_size_m,
                )
                baseline_rows.append(
                    {
                        "mask_id": mask_item["mask_id"],
                        "mask_type": mask_item["mask_type"],
                        "cloud_fraction": mask_item["cloud_fraction"],
                        "scenario": item.key,
                        "label": item.label,
                        "truth_source": scene.truth_source,
                        **{key: _roundable(value) for key, value in metrics.items()},
                    }
                )

    return {
        "rows": rows,
        "baseline_rows": baseline_rows,
        "sensitivity_rows": run_sensitivity_analysis(pixel_size_m=scene.pixel_size_m),
        "dem_rows": run_dem_sensitivity_analysis(pixel_size_m=scene.pixel_size_m),
        "scene": {
            "shape": list(scene.target["water_score"].shape),
            "pixel_size_m": scene.pixel_size_m,
            "reference_tide_m": scene.reference_tide_m,
            "target_tide_m": scene.target_tide_m,
            "truth_source": scene.truth_source,
            "mask_count": len(masks),
            "mask_types": sorted({item["mask_type"] for item in masks}),
        },
    }


def _shift_metrics(line_before: np.ndarray, line_after: np.ndarray, pixel_size_m: float) -> tuple[float, float]:
    displacement = np.asarray(line_after, dtype=np.float64) - np.asarray(line_before, dtype=np.float64)
    return float(np.mean(displacement[:, 1]) * pixel_size_m), float(np.mean(np.linalg.norm(displacement, axis=1)) * pixel_size_m)


def _sensitivity_dem(height: int, width: int, shoreline_y: float, slope_percent: float, *, perturbed: bool) -> np.ndarray:
    rows, cols = np.indices((height, width), dtype=np.float32)
    dem = (rows - shoreline_y) * (slope_percent / 100.0) * 10.0
    if perturbed:
        dem = dem + 0.35 * np.sin(cols / 41.0) + 0.20 * np.cos(rows / 23.0)
    return dem.astype(np.float32)


def run_sensitivity_analysis(
    *,
    slopes_percent: Iterable[float] = (0.5, 1.0, 2.0, 5.0),
    deltas_m: Iterable[float] = (-0.40, -0.20, 0.0, 0.20, 0.40),
    pixel_size_m: float = 10.0,
) -> list[dict]:
    """Quantify the first-order ``Delta x = Delta z / s`` response."""

    rows = []
    height, width, y = 180, 360, 80.0
    line = np.column_stack([np.linspace(15, width - 15, 120), np.full(120, y)]).astype(np.float32)
    profile = _profile(height, width, pixel_size_m)
    for slope in slopes_percent:
        for delta in deltas_m:
            dem = _sensitivity_dem(height, width, y, float(slope), perturbed=False)
            correction = apply_tidal_level_normalization(
                [line], dem_data=dem, profile=profile,
                source_level_m=float(delta), target_level_m=0.0,
                min_slope_percent=float(slope), max_shift_m=1000.0,
                max_reference_elevation_m=20.0, shift_smoothing_sigma_vertices=0.0,
            )
            observed_signed, observed_abs = _shift_metrics(line, correction["shorelines"][0], pixel_size_m)
            expected_signed = -float(delta) / (float(slope) / 100.0)
            rows.append(
                {
                    "terrain_slope_percent": float(slope),
                    "slope_floor_percent": float(slope),
                    "delta_z_m": float(delta),
                    "expected_delta_x_m": expected_signed,
                    "observed_delta_x_m": observed_signed,
                    "observed_abs_shift_m": observed_abs,
                    "absolute_shift_error_m": abs(observed_signed - expected_signed),
                    "status": "SYNTHETIC_ANALYTIC_SLOPE_RESPONSE",
                }
            )
    return rows


def run_dem_sensitivity_analysis(
    *,
    slopes_percent: Iterable[float] = (0.5, 1.0, 2.0, 5.0),
    deltas_m: Iterable[float] = (-0.40, -0.20, 0.20, 0.40),
    pixel_size_m: float = 10.0,
) -> list[dict]:
    """Measure propagation of a controlled GLO-30-like DEM perturbation.

    The perturbation is intentionally synthetic. It tests the mechanism by
    which DEM-gradient error propagates into horizontal correction; it is not a
    claim about the empirical vertical error of Copernicus GLO-30 at Da Nang.
    """

    rows = []
    height, width, y = 180, 360, 80.0
    line = np.column_stack([np.linspace(15, width - 15, 120), np.full(120, y)]).astype(np.float32)
    profile = _profile(height, width, pixel_size_m)
    for slope in slopes_percent:
        true_dem = _sensitivity_dem(height, width, y, float(slope), perturbed=False)
        perturbed_dem = _sensitivity_dem(height, width, y, float(slope), perturbed=True)
        for delta in deltas_m:
            true_correction = apply_tidal_level_normalization(
                [line], dem_data=true_dem, profile=profile,
                source_level_m=float(delta), target_level_m=0.0,
                min_slope_percent=0.5, max_shift_m=1000.0,
                max_reference_elevation_m=20.0, shift_smoothing_sigma_vertices=0.0,
            )
            perturbed_correction = apply_tidal_level_normalization(
                [line], dem_data=perturbed_dem, profile=profile,
                source_level_m=float(delta), target_level_m=0.0,
                min_slope_percent=0.5, max_shift_m=1000.0,
                max_reference_elevation_m=20.0, shift_smoothing_sigma_vertices=0.0,
            )
            true_signed, _ = _shift_metrics(line, true_correction["shorelines"][0], pixel_size_m)
            perturbed_signed, _ = _shift_metrics(line, perturbed_correction["shorelines"][0], pixel_size_m)
            rows.append(
                {
                    "terrain_slope_percent": float(slope),
                    "delta_z_m": float(delta),
                    "ideal_delta_x_m": true_signed,
                    "perturbed_dem_delta_x_m": perturbed_signed,
                    "dem_induced_shift_error_m": float(abs(perturbed_signed - true_signed)),
                    "dem_vertical_perturbation_amplitude_m": 0.55,
                    "dem_source": "synthetic_GLO30_like_perturbation",
                    "status": "SYNTHETIC_DEM_PROPAGATION_NOT_EMPIRICAL_GLO30_ACCURACY",
                }
            )
    return rows
