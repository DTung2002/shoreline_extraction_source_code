"""Export paper-ready single-band rasters from an in-memory scene."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio


def _write_single_band(path: Path, array, profile: dict, *, dtype: str, nodata=None) -> None:
    data = np.asarray(array)
    if data.ndim != 2:
        raise ValueError(f"Expected a two-dimensional raster, got shape {data.shape}.")

    if dtype.startswith("float"):
        data = np.asarray(data, dtype=np.float32)
        if nodata is not None:
            data = np.where(np.isfinite(data), data, nodata).astype(np.float32)
    else:
        data = data.astype(dtype)

    output_profile = {
        "driver": "GTiff",
        "height": int(data.shape[0]),
        "width": int(data.shape[1]),
        "count": 1,
        "dtype": dtype,
        "crs": profile.get("crs"),
        "transform": profile.get("transform"),
        "compress": "deflate",
        "predictor": 2 if dtype.startswith("float") else 1,
    }
    if nodata is not None:
        output_profile["nodata"] = nodata

    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", **output_profile) as dataset:
        dataset.write(data, 1)


def save_scene_raster_artifacts(scene_inputs: dict, output_root) -> dict[str, str]:
    """Save the scene fields needed for paper figures and audit reproduction."""
    profile = scene_inputs.get("profile") or {}
    if not profile.get("transform") or not profile.get("crs"):
        return {}

    raster_root = Path(output_root) / "raster"
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    nodata_mask = np.asarray(
        scene_inputs.get("nodata_mask", np.zeros_like(clear_mask, dtype=bool)),
        dtype=bool,
    )
    score = scene_inputs.get("water_score_observed", scene_inputs.get("water_score"))
    if score is None:
        return {}
    score = np.asarray(score, dtype=np.float32)
    valid_observation = clear_mask & (~nodata_mask) & np.isfinite(score)

    fields = {
        "awei_sh": (scene_inputs.get("awei"), "float32", -9999.0),
        "water_score_raw": (scene_inputs.get("water_score_raw"), "float32", -9999.0),
        "water_score": (score, "float32", -9999.0),
        "clear_mask": (clear_mask, "uint8", None),
        "nodata_mask": (nodata_mask, "uint8", None),
        "valid_observation_mask": (valid_observation, "uint8", None),
        "land_mask": (scene_inputs.get("land_mask"), "uint8", None),
        "dem": (scene_inputs.get("dem_data"), "float32", -9999.0),
        "slope_rise_run": (scene_inputs.get("slope"), "float32", -9999.0),
        "slope_degrees": (scene_inputs.get("slope_degrees"), "float32", -9999.0),
        "slope_penalty": (scene_inputs.get("slope_penalty"), "float32", -9999.0),
    }

    outputs = {}
    expected_shape = score.shape
    for name, (array, dtype, nodata) in fields.items():
        if array is None:
            continue
        array = np.asarray(array)
        if array.shape != expected_shape:
            continue
        path = raster_root / f"{name}.tif"
        _write_single_band(path, array, profile, dtype=dtype, nodata=nodata)
        outputs[name] = path.as_posix()
    return outputs
