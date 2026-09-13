import numpy as np
import rasterio
from rasterio.transform import from_origin

from src.io.save_raster import save_scene_raster_artifacts


def test_save_scene_raster_artifacts_preserves_georeferencing(tmp_path):
    shape = (6, 8)
    scene_inputs = {
        "profile": {
            "transform": from_origin(500000.0, 1800000.0, 10.0, 10.0),
            "crs": "EPSG:32648",
        },
        "awei": np.zeros(shape, dtype=np.float32),
        "water_score_raw": np.full(shape, 0.4, dtype=np.float32),
        "water_score": np.full(shape, 0.5, dtype=np.float32),
        "clear_mask": np.ones(shape, dtype=bool),
        "nodata_mask": np.zeros(shape, dtype=bool),
        "land_mask": np.zeros(shape, dtype=bool),
        "dem_data": np.ones(shape, dtype=np.float32),
        "slope": np.ones(shape, dtype=np.float32),
        "slope_degrees": np.ones(shape, dtype=np.float32),
        "slope_penalty": np.zeros(shape, dtype=np.float32),
    }

    outputs = save_scene_raster_artifacts(scene_inputs, tmp_path / "postprocessing")

    assert set(outputs) == {
        "awei_sh",
        "water_score_raw",
        "water_score",
        "clear_mask",
        "nodata_mask",
        "valid_observation_mask",
        "land_mask",
        "dem",
        "slope_rise_run",
        "slope_degrees",
        "slope_penalty",
    }
    with rasterio.open(outputs["awei_sh"]) as dataset:
        assert dataset.crs.to_string() == "EPSG:32648"
        assert dataset.transform == scene_inputs["profile"]["transform"]
        assert dataset.width == shape[1]
        assert dataset.height == shape[0]
        assert dataset.count == 1
