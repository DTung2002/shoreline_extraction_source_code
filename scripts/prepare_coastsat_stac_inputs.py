"""Prepare AOI-cropped Sentinel-2 COG inputs for a later CoastSat run.

The script discovers the four archived target scenes through the public STAC
API, reads only the AOI window from remote COG assets, and writes local
georeferenced GeoTIFFs. It does not install or execute CoastSat.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import math
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import requests
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.warp import reproject
import tifffile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config.config import DEFAULT_AOI_GEOJSON
from src.io.stac_search import (
    DEFAULT_STAC_API_URL,
    get_band_asset_urls,
    search_sentinel2_items,
)


DEFAULT_OUTPUT = ROOT / "data" / "output" / "coastsat_stac_inputs"
DEFAULT_BATCH_ROOT = ROOT / "data" / "output_batch"
SCENES = {
    "A": ("2026-03-17", "S2B_48PZC_20260317_0_L2A"),
    "B": ("2026-03-22", "S2C_48PZC_20260322_0_L2A"),
    "C": ("2026-04-16", "S2B_48PZC_20260416_0_L2A"),
    "D": ("2026-05-06", "S2B_48PZC_20260506_0_L2A"),
}
REQUIRED_BANDS = ("B02", "B03", "B04", "B08", "B11", "SCL")


def _http_range(url: str, start: int, end: int) -> bytes:
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                headers={"Range": f"bytes={start}-{end}"},
                timeout=(20, 120),
            )
            response.raise_for_status()
            payload = response.content
            if response.status_code != 206 or len(payload) != end - start + 1:
                raise RuntimeError(
                    f"Expected HTTP 206 range {start}-{end}, got "
                    f"status={response.status_code}, bytes={len(payload)}"
                )
            return payload
        except (requests.RequestException, RuntimeError):
            if attempt == 2:
                raise
    raise RuntimeError("unreachable")


def _read_cog_window(url: str, target_profile: dict, resampling: Resampling, *, max_workers: int = 6) -> np.ndarray:
    """Read only the target AOI from a tiled, deflate-compressed Sentinel COG.

    GDAL's remote reader can issue very slow sequential range requests against
    this public bucket. The small TIFF header and only intersecting tile ranges
    are fetched concurrently here, then decoded with the TIFF predictor.
    """

    with rasterio.open(url) as source:
        source_profile = source.profile.copy()
        source_transform = source.transform
        source_crs = source.crs
        window = rasterio.windows.from_bounds(
            *rasterio.transform.array_bounds(
                target_profile["height"],
                target_profile["width"],
                target_profile["transform"],
            ),
            transform=source_transform,
        )
        col0 = max(0, math.floor(window.col_off))
        row0 = max(0, math.floor(window.row_off))
        col1 = min(source.width, math.ceil(window.col_off + window.width))
        row1 = min(source.height, math.ceil(window.row_off + window.height))

    header = _http_range(url, 0, 65535)
    page = tifffile.TiffFile(io.BytesIO(header)).pages[0]
    if not page.is_tiled or int(page.tags["Compression"].value) != 8:
        raise RuntimeError(f"Unsupported COG layout for {url}")
    tile_width = int(page.tilewidth)
    tile_length = int(page.tilelength)
    tile_offsets = tuple(int(value) for value in page.tags["TileOffsets"].value)
    tile_counts = tuple(int(value) for value in page.tags["TileByteCounts"].value)
    predictor = int(page.tags.get("Predictor").value) if page.tags.get("Predictor") else 1
    dtype = np.dtype(page.dtype).newbyteorder("<")
    tile_columns = math.ceil(int(source_profile["width"]) / tile_width)
    tile_row_start = row0 // tile_length
    tile_row_stop = math.ceil(row1 / tile_length)
    tile_col_start = col0 // tile_width
    tile_col_stop = math.ceil(col1 / tile_width)
    tile_indices = [
        row * tile_columns + col
        for row in range(tile_row_start, tile_row_stop)
        for col in range(tile_col_start, tile_col_stop)
    ]

    def fetch_tile(index: int):
        payload = _http_range(url, tile_offsets[index], tile_offsets[index] + tile_counts[index] - 1)
        raw = zlib.decompress(payload)
        expected = tile_width * tile_length * dtype.itemsize
        if len(raw) != expected:
            raise RuntimeError(f"Unexpected tile byte count for {url}: {len(raw)} != {expected}")
        tile = np.frombuffer(raw, dtype=dtype).reshape(tile_length, tile_width)
        if predictor == 2:
            if not np.issubdtype(dtype, np.unsignedinteger):
                raise RuntimeError(f"Unsupported TIFF predictor dtype: {dtype}")
            modulus = 1 << (8 * dtype.itemsize)
            tile = (np.cumsum(tile.astype(np.uint64), axis=1, dtype=np.uint64) % modulus).astype(dtype)
        return index, tile

    logging.info(
        "COG window %s: source=%sx%s, tiles=%d, window=(%d:%d,%d:%d)",
        Path(url).name,
        source_profile["width"],
        source_profile["height"],
        len(tile_indices),
        col0,
        col1,
        row0,
        row1,
    )
    tiles = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for index, tile in executor.map(fetch_tile, tile_indices):
            tiles[index] = tile

    mosaic = np.zeros(
        ((tile_row_stop - tile_row_start) * tile_length, (tile_col_stop - tile_col_start) * tile_width),
        dtype=dtype,
    )
    for index, tile in tiles.items():
        tile_row, tile_col = divmod(index, tile_columns)
        y0 = (tile_row - tile_row_start) * tile_length
        x0 = (tile_col - tile_col_start) * tile_width
        mosaic[y0:y0 + tile_length, x0:x0 + tile_width] = tile

    crop = mosaic[
        row0 - tile_row_start * tile_length:row1 - tile_row_start * tile_length,
        col0 - tile_col_start * tile_width:col1 - tile_col_start * tile_width,
    ]
    crop_transform = source_transform * Affine.translation(col0, row0)
    destination = np.zeros((target_profile["height"], target_profile["width"]), dtype=dtype)
    reproject(
        crop,
        destination,
        src_transform=crop_transform,
        src_crs=source_crs,
        dst_transform=target_profile["transform"],
        dst_crs=target_profile["crs"],
        resampling=resampling,
    )
    return destination


def _find_item(date: str, scene_id: str, stac_api_url: str) -> dict:
    items = search_sentinel2_items(
        DEFAULT_AOI_GEOJSON,
        start_date=date,
        end_date=date,
        max_items=25,
        stac_api_url=stac_api_url,
        cloud_cover_max=None,
    )
    for item in items:
        if item.get("id") == scene_id:
            return item
    found = ", ".join(str(item.get("id")) for item in items)
    raise RuntimeError(f"STAC scene {scene_id} was not found for {date}; found: {found}")


def _write_band(path: Path, data: np.ndarray, template_profile: dict) -> None:
    profile = template_profile.copy()
    profile.update(
        driver="GTiff",
        count=1,
        dtype=str(data.dtype),
        compress="deflate",
        predictor=2 if np.issubdtype(data.dtype, np.integer) else 3,
        # The archived target raster is 1663 rows high.  Keep the output
        # scanline-based so GDAL does not inherit an invalid tile block size
        # from that non-multiple-of-16 AOI height.
        tiled=False,
        nodata=0,
    )
    profile.pop("blockxsize", None)
    profile.pop("blockysize", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data, 1)


def prepare_case(case_id: str, *, output_dir: Path, batch_root: Path, stac_api_url: str, max_workers: int) -> dict:
    date, scene_id = SCENES[case_id]
    item = _find_item(date, scene_id, stac_api_url)
    asset_urls = get_band_asset_urls(item, required_bands=list(REQUIRED_BANDS))
    case_root = batch_root / f"case_{case_id}" / "postprocessing" / "raster" / "water_score.tif"
    if not case_root.exists():
        raise FileNotFoundError(f"Archived target profile not found: {case_root}")

    case_output = output_dir / f"case_{case_id}" / scene_id
    case_output.mkdir(parents=True, exist_ok=True)
    with rasterio.open(case_root) as template_ds:
        target_profile = template_ds.profile.copy()
        target_profile.update(count=1)

    arrays = {}
    for band in REQUIRED_BANDS:
        band_path = case_output / f"{band}.tif"
        if band_path.exists():
            logging.info("Reusing existing %s %s", case_id, band)
            with rasterio.open(band_path) as existing:
                data = existing.read(1)
        else:
            logging.info("Reading %s %s from remote COG", case_id, band)
            resampling = Resampling.nearest if band == "SCL" else Resampling.bilinear
            data = _read_cog_window(
                asset_urls[band],
                target_profile,
                resampling,
                max_workers=max_workers,
            )
        arrays[band] = data
        if not band_path.exists():
            _write_band(band_path, data, target_profile)

    rgb = np.stack([arrays["B04"], arrays["B03"], arrays["B02"]], axis=0)
    rgb_profile = target_profile.copy()
    rgb_profile.update(
        driver="GTiff",
        count=3,
        dtype=str(rgb.dtype),
        compress="deflate",
        predictor=2 if np.issubdtype(rgb.dtype, np.integer) else 3,
        tiled=False,
        nodata=0,
    )
    rgb_profile.pop("blockxsize", None)
    rgb_profile.pop("blockysize", None)
    with rasterio.open(case_output / "RGB_B04_B03_B02.tif", "w", **rgb_profile) as dst:
        dst.write(rgb)

    (case_output / "aoi.geojson").write_text(
        json.dumps({"type": "Feature", "properties": {}, "geometry": DEFAULT_AOI_GEOJSON}, indent=2),
        encoding="utf-8",
    )
    metadata = {
        "case_id": case_id,
        "date": date,
        "scene_id": scene_id,
        "stac_api": stac_api_url,
        "collection": "sentinel-2-l2a",
        "datetime": item.get("properties", {}).get("datetime"),
        "scene_cloud_cover_pct": item.get("properties", {}).get("eo:cloud_cover"),
        "source_status": "STAC_REMOTE_COG_AOI_CROP",
        "coordinate_reference_system": str(target_profile.get("crs")),
        "shape": [int(target_profile["height"]), int(target_profile["width"])],
        "pixel_size_m": [abs(float(target_profile["transform"].a)), abs(float(target_profile["transform"].e))],
        "bands": list(REQUIRED_BANDS),
        "rgb_band_order": ["B04", "B03", "B02"],
        "coastsat_ready": False,
        "coastsat_note": "Georeferenced AOI crop prepared; CoastSat environment and adapter execution are still required.",
    }
    (case_output / "scene_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--batch-root", default=str(DEFAULT_BATCH_ROOT))
    parser.add_argument("--stac-api-url", default=DEFAULT_STAC_API_URL)
    parser.add_argument("--max-workers", type=int, default=6)
    parser.add_argument("--case", dest="case_ids", action="append", choices=tuple(SCENES), help="Prepare only this case; repeat for multiple cases.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    output_dir = Path(args.output_dir).resolve()
    batch_root = Path(args.batch_root).resolve()
    case_ids = tuple(args.case_ids) if args.case_ids else tuple(SCENES)
    records = [prepare_case(case_id, output_dir=output_dir, batch_root=batch_root, stac_api_url=args.stac_api_url, max_workers=args.max_workers) for case_id in case_ids]
    merged_records = {}
    manifest_path = output_dir / "stac_input_manifest_2026.json"
    if manifest_path.exists():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            merged_records.update({record["case_id"]: record for record in previous.get("cases", [])})
        except (json.JSONDecodeError, OSError):
            logging.warning("Existing STAC manifest could not be reused; rebuilding it")
    merged_records.update({record["case_id"]: record for record in records})
    manifest = {
        "schema_version": "1.0",
        "status": "STAC_AOI_CROPS_PREPARED",
        "purpose": "Inputs prepared for a later CoastSat benchmark; CoastSat not executed by this script.",
        "stac_api": args.stac_api_url,
        "cases": [merged_records[case_id] for case_id in SCENES if case_id in merged_records],
    }
    (output_dir / "stac_input_manifest_2026.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared {len(records)} STAC AOI input case(s) under {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
