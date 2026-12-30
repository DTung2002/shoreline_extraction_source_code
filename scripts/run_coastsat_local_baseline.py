"""Run the CoastSat shoreline core on locally prepared Sentinel-2 crops.

This adapter does not call Google Earth Engine.  It converts the STAC crops to
the local file layout expected by CoastSat, uses SCL cloud classes to build a
QA60-compatible mask and a cloud-probability band, then calls CoastSat's
``SDS_shoreline.extract_shorelines`` for the four target scenes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT_ROOT = ROOT / "data" / "output" / "coastsat_stac_inputs"
DEFAULT_OUTPUT_ROOT = ROOT / "data" / "output" / "external_baseline_benchmark" / "coastsat"
SCENES = {
    "A": ("2026-03-17", "S2B_48PZC_20260317_0_L2A"),
    "B": ("2026-03-22", "S2C_48PZC_20260322_0_L2A"),
    "C": ("2026-04-16", "S2B_48PZC_20260416_0_L2A"),
    "D": ("2026-05-06", "S2B_48PZC_20260506_0_L2A"),
}


def _load_gdal():
    from osgeo import gdal

    return gdal


def _read_band(gdal, path: Path) -> tuple[np.ndarray, object]:
    dataset = gdal.Open(str(path), gdal.GA_ReadOnly)
    if dataset is None:
        raise FileNotFoundError(path)
    return dataset.GetRasterBand(1).ReadAsArray(), dataset


def _write_single_band(gdal, path: Path, array: np.ndarray, template, dtype) -> None:
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(str(path), template.RasterXSize, template.RasterYSize, 1, dtype, options=["COMPRESS=DEFLATE"])
    dataset.SetGeoTransform(template.GetGeoTransform())
    dataset.SetProjection(template.GetProjection())
    dataset.GetRasterBand(1).WriteArray(array)
    dataset.FlushCache()
    dataset = None


def _write_stack(gdal, path: Path, arrays: list[np.ndarray], template) -> None:
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(str(path), template.RasterXSize, template.RasterYSize, len(arrays), gdal.GDT_UInt16, options=["COMPRESS=DEFLATE"])
    dataset.SetGeoTransform(template.GetGeoTransform())
    dataset.SetProjection(template.GetProjection())
    for index, array in enumerate(arrays, start=1):
        dataset.GetRasterBand(index).WriteArray(array.astype(np.uint16, copy=False))
    dataset.FlushCache()
    dataset = None


def _prepare_local_layout(gdal, case_id: str, input_root: Path, work_root: Path) -> tuple[dict, Path]:
    date, scene_id = SCENES[case_id]
    source = input_root / f"case_{case_id}" / scene_id
    if not source.exists():
        raise FileNotFoundError(f"STAC input folder not found: {source}")

    sitename = scene_id
    scene_root = work_root / sitename
    ms_dir = scene_root / "S2" / "ms"
    swir_dir = scene_root / "S2" / "swir"
    mask_dir = scene_root / "S2" / "mask"
    for folder in (ms_dir, swir_dir, mask_dir):
        folder.mkdir(parents=True, exist_ok=True)

    b02, template = _read_band(gdal, source / "B02.tif")
    b03, _ = _read_band(gdal, source / "B03.tif")
    b04, _ = _read_band(gdal, source / "B04.tif")
    b08, _ = _read_band(gdal, source / "B08.tif")
    b11, _ = _read_band(gdal, source / "B11.tif")
    scl, _ = _read_band(gdal, source / "SCL.tif")

    # CoastSat's S2 reader expects the last 10 m band to be cloud probability
    # and the separate QA raster to contain QA60 bits.  Earth Search exposes
    # L2A SCL rather than QA60 as a COG, so map SCL cloud classes explicitly.
    cloud_classes = np.isin(scl, [8, 9, 10])
    cloud_probability = np.where(cloud_classes, 100, 0).astype(np.uint16)
    qa60 = np.zeros(scl.shape, dtype=np.uint16)
    qa60[np.isin(scl, [8, 9])] = 1024
    qa60[scl == 10] = 2048

    stem = f"{date.replace('-', '')}T0323{case_id}_ms"
    ms_path = ms_dir / f"{stem}.tif"
    swir_path = swir_dir / f"{stem.replace('_ms', '_swir')}.tif"
    mask_path = mask_dir / f"{stem.replace('_ms', '_mask')}.tif"
    _write_stack(gdal, ms_path, [b02, b03, b04, b08, cloud_probability], template)
    _write_single_band(gdal, swir_path, b11, template, gdal.GDT_UInt16)
    _write_single_band(gdal, mask_path, qa60, template, gdal.GDT_UInt16)

    metadata = {
        "case_id": case_id,
        "scene_id": scene_id,
        "date": date,
        "coastsat_filename": ms_path.name,
        "scl_cloud_fraction": float(np.mean(cloud_classes)),
        "cloud_mask_adapter": "SCL classes 8/9 -> QA60 1024; class 10 -> QA60 2048; cloud probability 100",
        "source_folder": str(source),
    }
    (scene_root / "local_adapter_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata, scene_root


def _run_one(gdal, coast_root: Path, case_id: str, input_root: Path, output_root: Path) -> dict:
    from coastsat import SDS_shoreline, SDS_tools

    metadata_info, scene_root = _prepare_local_layout(gdal, case_id, input_root, coast_root / "work")
    date = metadata_info["date"]
    scene_id = metadata_info["scene_id"]
    filename = metadata_info["coastsat_filename"]
    acquisition = datetime.fromisoformat(f"{date}T03:23:39+00:00").astimezone(timezone.utc)
    inputs = {
        "sitename": scene_id,
        "filepath": str(coast_root / "work"),
        "polygon": [],
        "dates": [date, date],
        "sat_list": ["S2"],
    }
    metadata = {
        "S2": {
            "filenames": [filename],
            "dates": [acquisition],
            "epsg": [32648],
            "acc_georef": [0.0],
        }
    }
    settings = {
        "cloud_thresh": 0.99,
        "dist_clouds": 300,
        "output_epsg": 32648,
        "check_detection": False,
        "adjust_detection": False,
        "save_figure": False,
        "min_beach_area": 1000,
        "min_length_sl": 500,
        "cloud_mask_issue": False,
        "sand_color": "default",
        "pan_off": True,
        "s2cloudless_prob": 40,
        "inputs": inputs,
    }
    output = SDS_shoreline.extract_shorelines(metadata, settings)
    output = SDS_tools.remove_duplicates(output)
    result_dir = output_root / scene_id
    result_dir.mkdir(parents=True, exist_ok=True)
    predicted = result_dir / "shoreline.geojson"
    gdf = SDS_tools.output_to_gdf(output, "lines")
    if gdf is None or len(gdf) == 0:
        status = "COASTSAT_COMPLETED_NO_SHORELINE"
        feature_count = 0
    else:
        gdf = gdf.set_crs(epsg=32648, allow_override=True)
        gdf.to_file(predicted, driver="GeoJSON", encoding="utf-8")
        status = "COASTSAT_COMPLETED"
        feature_count = int(len(gdf))
    run_record = {
        **metadata_info,
        "status": status,
        "feature_count": feature_count,
        "output_geojson": str(predicted),
        "settings": settings,
        "note": "CoastSat core run on local STAC crops; cloud mask adapted from Sentinel-2 L2A SCL.",
    }
    (result_dir / "coastsat_run_metadata.json").write_text(json.dumps(run_record, indent=2, default=str) + "\n", encoding="utf-8")
    return run_record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coastsat-source", required=True, help="Cloned CoastSat repository root")
    parser.add_argument("--input-root", default=str(DEFAULT_INPUT_ROOT))
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    parser.add_argument("--case", dest="case_ids", action="append", choices=tuple(SCENES))
    args = parser.parse_args()
    coast_source = Path(args.coastsat_source).resolve()
    sys.path.insert(0, str(coast_source))
    os.chdir(coast_source)
    gdal = _load_gdal()
    input_root = Path(args.input_root).resolve()
    output_root = Path(args.output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    coast_root = output_root.parent / "coastsat_local_adapter"
    coast_root.mkdir(parents=True, exist_ok=True)
    case_ids = tuple(args.case_ids) if args.case_ids else tuple(SCENES)
    records = []
    for case_id in case_ids:
        print(f"Running CoastSat local core for case {case_id}", flush=True)
        try:
            records.append(_run_one(gdal, coast_root, case_id, input_root, output_root))
        except Exception as exc:  # preserve per-case failure and continue A-D
            record = {"case_id": case_id, "scene_id": SCENES[case_id][1], "status": f"COASTSAT_FAILED_{type(exc).__name__}", "error": str(exc)}
            records.append(record)
            print(f"Case {case_id} failed: {type(exc).__name__}: {exc}", flush=True)
    manifest = {
        "schema_version": "1.0",
        "status": "COASTSAT_LOCAL_CORE_RUN",
        "source": str(coast_source),
        "cases": records,
        "warning": "This is a local CoastSat core run using an explicit SCL-to-QA adapter; it is not a Google Earth Engine retrieval run.",
    }
    (output_root / "coastsat_run_manifest_2026.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"Wrote CoastSat local outputs under {output_root}")
    return 0 if all(record["status"].startswith("COASTSAT_COMPLETED") for record in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
