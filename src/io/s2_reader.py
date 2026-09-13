from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
import logging
import os

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.transform import array_bounds

from src.io.copernicus_auth import (
    get_copernicus_access_token,
    is_copernicus_dataspace_url,
)

VALID_BANDS = {"B02", "B03", "B04", "B08", "B11", "B12", "QA60", "SCL", "TCI"}
BAND_RESOLUTION = {
    "B02": "R10m",
    "B03": "R10m",
    "B04": "R10m",
    "B08": "R10m",
    "B11": "R20m",
    "B12": "R20m",
    "QA60": "R60m",
    "SCL": "R20m",
    "TCI": "R10m",
}
RGB_BANDS = ("B04", "B03", "B02")


def _normalize_safe_root(safe_root):
    return str(Path(safe_root).resolve())


def _resolve_granule_root(safe_root):
    safe_root = Path(safe_root)
    if not safe_root.exists():
        raise FileNotFoundError(f"SAFE folder not found: {safe_root}")

    if safe_root.is_file():
        raise ValueError("read_band expects a Sentinel-2 .SAFE folder, not a file path")

    granule_root = safe_root / "GRANULE"
    if not granule_root.exists():
        nested_safe = next(
            (p for p in safe_root.iterdir() if p.is_dir() and p.name.upper().endswith(".SAFE")),
            None,
        )
        if nested_safe is not None and (nested_safe / "GRANULE").exists():
            granule_root = nested_safe / "GRANULE"

    if not granule_root.exists():
        raise FileNotFoundError(
            f"GRANULE folder not found under {safe_root}. "
            "Check that this is a Sentinel-2 .SAFE product."
        )
    return granule_root


@lru_cache(maxsize=16)
def _discover_band_paths(safe_root):
    granule_root = _resolve_granule_root(safe_root)
    band_candidates = {band: [] for band in VALID_BANDS}
    for path in granule_root.rglob("*.jp2"):
        for band in VALID_BANDS:
            if f"_{band}_" in path.name:
                band_candidates[band].append(path)

    resolved = {}
    for band, candidates in band_candidates.items():
        if not candidates:
            continue
        preferred_resolution = BAND_RESOLUTION[band]
        preferred = [path for path in candidates if preferred_resolution in str(path)]
        resolved[band] = str(preferred[0] if preferred else candidates[0])
    return resolved


def _target_bounds(target_profile):
    return array_bounds(
        target_profile["height"],
        target_profile["width"],
        target_profile["transform"],
    )


def get_band_profile(safe_root, band="B03"):
    safe_root = Path(safe_root)
    band = band.upper()

    if band not in VALID_BANDS:
        raise ValueError(f"Unsupported band: {band}")

    band_paths = _discover_band_paths(_normalize_safe_root(safe_root))
    band_path = band_paths.get(band)
    if band_path is None:
        raise FileNotFoundError(f"Band {band} not found in {safe_root}")

    with rasterio.open(band_path) as src:
        return src.profile.copy()


def read_band(safe_root, band, target_profile=None, resampling=None):
    safe_root = Path(safe_root)
    band = band.upper()

    if band not in VALID_BANDS:
        raise ValueError(f"Unsupported band: {band}")

    band_paths = _discover_band_paths(_normalize_safe_root(safe_root))
    band_path = band_paths.get(band)
    if band_path is None:
        raise FileNotFoundError(f"Band {band} not found in {safe_root}")

    with rasterio.open(band_path) as src:
        if resampling is None:
            resampling = Resampling.bilinear

        if src.count >= 3:
            if target_profile is None:
                return src.read([1, 2, 3]), src.profile.copy()

            min_x, min_y, max_x, max_y = _target_bounds(target_profile)
            window = src.window(min_x, min_y, max_x, max_y)
            data = src.read(
                [1, 2, 3],
                window=window,
                out_shape=(3, target_profile["height"], target_profile["width"]),
                resampling=resampling,
            )
        else:
            if target_profile is None:
                return src.read(1), src.profile.copy()

            min_x, min_y, max_x, max_y = _target_bounds(target_profile)
            window = src.window(min_x, min_y, max_x, max_y)
            data = src.read(
                1,
                window=window,
                out_shape=(target_profile["height"], target_profile["width"]),
                resampling=resampling,
            )

        profile = src.profile.copy()
        profile.update(
            {
                "height": target_profile["height"],
                "width": target_profile["width"],
                "transform": target_profile["transform"],
                "crs": target_profile["crs"],
            }
        )
        return data, profile


def read_tci(safe_root, target_profile=None):
    """
    Read the original Sentinel-2 True Color Image (TCI) from the SAFE product.
    Returns a normalized RGB array (0.0 - 1.0).
    """
    data, profile = read_band(
        safe_root,
        "TCI",
        target_profile=target_profile,
        resampling=Resampling.nearest,
    )
    
    # data will be (3, H, W) for TCI
    if data.ndim == 3:
        # Reorder to (H, W, 3)
        data = np.transpose(data, (1, 2, 0))
    
    # Normalize 8-bit to float
    return data.astype(np.float32) / 255.0, profile






def load_s2_bands(safe_path, target_profile=None):
    """
    Read the 6 required Sentinel-2 bands (B02, B03, B04, B08, B11, B12)
    and resample them to a common 10m grid (matching B03).
    
    Returns:
        tuple: (b02, b03, b04, nir, swir, swir2, reference_profile)
    """
    reference_profile = target_profile or get_band_profile(safe_path, "B03")
    b02, _ = read_band(safe_path, "B02", target_profile=reference_profile, resampling=Resampling.bilinear)
    b03, _ = read_band(safe_path, "B03", target_profile=reference_profile, resampling=Resampling.bilinear)
    b04, _ = read_band(safe_path, "B04", target_profile=reference_profile, resampling=Resampling.bilinear)
    nir, _ = read_band(safe_path, "B08", target_profile=reference_profile, resampling=Resampling.bilinear)
    swir, _ = read_band(safe_path, "B11", target_profile=reference_profile, resampling=Resampling.bilinear)
    swir2, _ = read_band(safe_path, "B12", target_profile=reference_profile, resampling=Resampling.bilinear)

    return b02, b03, b04, nir, swir, swir2, reference_profile


def _safe_band_name(band: str) -> str:
    """Normalize band name: handle numeric suffixes like 'B8' -> 'B08'."""
    band = band.upper()
    if band.startswith("B") and len(band) == 2 and band[1:].isdigit():
        return f"B0{band[1:]}"
    return band


def _resolve_band_cog_url(asset_urls: dict, band: str) -> str:
    """
    Resolve the COG URL for a band from a dict of STAC asset URLs.
    Accepts both local file paths and HTTP URLs.
    """
    band_key = _safe_band_name(band)
    url = asset_urls.get(band_key) or asset_urls.get(band) or asset_urls.get(band.lower())
    if url is None:
        raise FileNotFoundError(
            f"Band {band} (normalized: {band_key}) not found in asset_urls. "
            f"Available keys: {list(asset_urls.keys())}"
        )
    return url


def _remote_rasterio_options(asset_href: str) -> dict:
    options = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "GDAL_HTTP_MULTIRANGE": os.environ.get("GDAL_HTTP_MULTIRANGE", "YES"),
        "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": os.environ.get("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES"),
        "GDAL_HTTP_CONNECTTIMEOUT": os.environ.get("GDAL_HTTP_CONNECTTIMEOUT", "30"),
        "GDAL_HTTP_TIMEOUT": os.environ.get("GDAL_HTTP_TIMEOUT", "120"),
        "GDAL_HTTP_LOW_SPEED_LIMIT": os.environ.get("GDAL_HTTP_LOW_SPEED_LIMIT", "1024"),
        "GDAL_HTTP_LOW_SPEED_TIME": os.environ.get("GDAL_HTTP_LOW_SPEED_TIME", "60"),
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.tiff",
    }
    if is_copernicus_dataspace_url(asset_href):
        token = get_copernicus_access_token()
        options["GDAL_HTTP_HEADERS"] = f"Authorization: Bearer {token}"
    return options


def _download_band_to_tempfile(band_href: str) -> Path:
    """
    Download a Copernicus Dataspace band COG to a temporary file via
    requests (which properly handles OData redirect and Azure SAS auth),
    bypassing GDAL's /vsicurl/ which cannot handle the CDSE URL scheme.

    Retries up to 3 times on transient connection errors (IncompleteRead,
    ConnectionError) with exponential backoff (2s, 4s, 8s).
    """
    import time as _time
    token = get_copernicus_access_token()
    headers = {"Authorization": f"Bearer {token}"}
    last_error = None
    for attempt in range(3):
        try:
            with requests.get(band_href, headers=headers, stream=True, timeout=(30, 600)) as response:
                response.raise_for_status()
                suffix = ".tif" if band_href.lower().endswith(".tif") else ".jp2"
                with NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                        tmp.write(chunk)
                    return Path(tmp.name)
        except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError) as exc:
            last_error = exc
            if attempt < 2:
                wait = 2 ** (attempt + 1)
                _time.sleep(wait)
                # Refresh token and get a fresh SAS URL per attempt
                token = get_copernicus_access_token(force_refresh=True)
                headers = {"Authorization": f"Bearer {token}"}
    raise last_error


def read_band_remote(
    asset_urls: dict,
    band: str,
    target_profile=None,
    resampling=None,
) -> tuple:
    """
    Read a single Sentinel-2 band from a remote COG URL (or local path).

    For Copernicus Dataspace URLs (dataspace.copernicus.eu), the full
    COG is downloaded via requests (which handles OData->SAS redirect
    correctly) to a temp file, then opened locally with rasterio.
    For other remote URLs, GDAL's /vsicurl/ is used directly.

    Args:
        asset_urls: Dict mapping band name -> COG URL (or local path).
        band: Band name e.g. 'B02', 'B03', 'B04', 'B08', 'B11', 'TCI'.
        target_profile: Optional rasterio profile dict for resampling target.
        resampling: rasterio Resampling method (default: bilinear).

    Returns:
        tuple: (data, profile)
            data is 2D array for single-band or 3D (H, W, C) for TCI.
    """
    band_href = _resolve_band_cog_url(asset_urls, band)
    if resampling is None:
        resampling = Resampling.bilinear

    if is_copernicus_dataspace_url(band_href):
        tmp_path = _download_band_to_tempfile(band_href)
        try:
            with rasterio.open(str(tmp_path)) as src:
                if src.count >= 3 and band.upper() == "TCI":
                    data, profile = _read_band_data(src, multimode=True, target_profile=target_profile, resampling=resampling)
                else:
                    data, profile = _read_band_data(src, multimode=False, target_profile=target_profile, resampling=resampling)
            return data, profile
        finally:
            tmp_path.unlink(missing_ok=True)

    remote_options = _remote_rasterio_options(band_href)
    with rasterio.Env(**remote_options), rasterio.open(band_href) as src:
        if src.count >= 3 and band.upper() == "TCI":
            data, profile = _read_band_data(src, multimode=True, target_profile=target_profile, resampling=resampling)
        else:
            data, profile = _read_band_data(src, multimode=False, target_profile=target_profile, resampling=resampling)

    return data, profile


def _read_band_data(src, *, multimode=False, target_profile=None, resampling=Resampling.bilinear):
    """Read band data from an open rasterio dataset."""
    if target_profile is None:
        if multimode:
            data = src.read([1, 2, 3])
        else:
            data = src.read(1)
        profile = src.profile.copy()
        if multimode:
            data = np.transpose(data, (1, 2, 0))
        return data, profile

    min_x, min_y, max_x, max_y = _target_bounds(target_profile)
    window = src.window(min_x, min_y, max_x, max_y)
    out_shape = (target_profile["height"], target_profile["width"])
    if multimode:
        data = src.read([1, 2, 3], window=window, out_shape=(3, *out_shape), resampling=resampling)
        data = np.transpose(data, (1, 2, 0))
    else:
        data = src.read(1, window=window, out_shape=out_shape, resampling=resampling)

    profile = src.profile.copy()
    profile.update({
        "height": target_profile["height"],
        "width": target_profile["width"],
        "transform": target_profile["transform"],
        "crs": target_profile["crs"],
    })
    return data, profile


def get_band_profile_remote(asset_urls: dict, band: str = "B03") -> dict:
    """
    Get the rasterio profile for a band from remote/local asset URLs.

    For CDSE URLs, downloads the COG to a temp file then reads the
    profile locally, avoiding GDAL /vsicurl/ range-request issues.

    Args:
        asset_urls: Dict mapping band name -> COG URL (or local path).
        band: Band name e.g. 'B02', 'B03', etc.

    Returns:
        Rasterio profile dict.
    """
    band_href = _resolve_band_cog_url(asset_urls, band)
    if is_copernicus_dataspace_url(band_href):
        tmp_path = _download_band_to_tempfile(band_href)
        try:
            with rasterio.open(str(tmp_path)) as src:
                return src.profile.copy()
        finally:
            tmp_path.unlink(missing_ok=True)

    with rasterio.Env(**_remote_rasterio_options(band_href)), rasterio.open(band_href) as src:
        return src.profile.copy()


def load_s2_bands_remote(
    asset_urls: dict,
    target_profile=None,
) -> tuple:
    """
    Read the 6 required Sentinel-2 bands (B02, B03, B04, B08, B11, B12)
    from remote COG URLs (or local paths) and resample to a common 10m grid.

    Args:
        asset_urls: Dict mapping band name -> COG URL.
        target_profile: Optional target rasterio profile (e.g. from get_band_profile_remote).

    Returns:
        tuple: (b02, b03, b04, nir, swir, swir2, reference_profile)
    """
    if target_profile is None:
        reference_profile = get_band_profile_remote(asset_urls, "B03")
    else:
        reference_profile = target_profile

    logger = logging.getLogger(__name__)
    bands = {}
    for band in ("B02", "B03", "B04", "B08", "B11", "B12"):
        logger.info("Reading remote band %s", band)
        bands[band], _ = read_band_remote(
            asset_urls,
            band,
            target_profile=reference_profile,
            resampling=Resampling.bilinear,
        )

    return (
        bands["B02"],
        bands["B03"],
        bands["B04"],
        bands["B08"],
        bands["B11"],
        bands["B12"],
        reference_profile,
    )
