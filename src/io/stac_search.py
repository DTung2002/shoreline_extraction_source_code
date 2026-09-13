"""
STAC search utilities for discovering Sentinel-2 L2A products
by AOI and acquisition date, returning asset URLs for individual bands.

This module avoids downloading full .SAFE products by using
Cloud-Optimized GeoTIFFs (COGs) served via STAC item assets.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from shapely.geometry import shape

logger = logging.getLogger(__name__)

# Default STAC API endpoint for Sentinel-2 on AWS
# Alternative: "https://earth-search.aws.element84.com/v1"
DEFAULT_STAC_API_URL = "https://earth-search.aws.element84.com/v1"

# Sentinel-2 L2A collection identifier on AWS
SENTINEL_2_L2A_COLLECTION = "sentinel-2-l2a"

# Band asset keys as named in STAC item assets
BAND_ASSET_KEYS = {
    "B02": ("blue", "B02", "B02_10m", "blue-jp2"),
    "B03": ("green", "B03", "B03_10m", "green-jp2"),
    "B04": ("red", "B04", "B04_10m", "red-jp2"),
    "B08": ("nir", "nir08", "B08", "B08_10m", "nir-jp2"),
    "B11": ("swir16", "B11", "B11_20m", "swir16-jp2"),
    "B12": ("swir22", "B12", "B12_20m", "swir22-jp2"),
    "TCI": ("visual", "TCI", "visual-jp2", "TCI_10m"),
    "SCL": ("scl", "SCL", "SCL_20m", "scl-jp2"),
    "AOT": ("aot", "AOT", "AOT_10m", "aot-jp2"),
    "WVP": ("wvp", "WVP", "WVP_10m", "wvp-jp2"),
}

# Resolution subfolders for COG assets
BAND_RESOLUTION = {
    "B02": "R10m",
    "B03": "R10m",
    "B04": "R10m",
    "B08": "R10m",
    "B11": "R20m",
    "B12": "R20m",
}


def _build_bbox(geojson_aoi: Dict[str, Any]) -> List[float]:
    """Extract bounding box [min_x, min_y, max_x, max_y] from a GeoJSON Polygon."""
    coords = geojson_aoi["coordinates"][0]
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return [min(xs), min(ys), max(xs), max(ys)]


def search_sentinel2_items(
    aoi_geojson: Dict[str, Any],
    start_date: str,
    end_date: Optional[str] = None,
    max_items: int = 10,
    stac_api_url: str = DEFAULT_STAC_API_URL,
    cloud_cover_max: Optional[float] = 80.0,
) -> List[Dict[str, Any]]:
    """
    Search Sentinel-2 L2A items via STAC API.

    Args:
        aoi_geojson: GeoJSON Polygon dict.
        start_date: Acquisition start date (YYYY-MM-DD).
        end_date: Acquisition end date (YYYY-MM-DD). Defaults to start_date.
        max_items: Maximum number of items to return.
        stac_api_url: STAC API root URL.
        cloud_cover_max: Maximum cloud cover percentage filter (None = no filter).

    Returns:
        List of STAC Feature dicts sorted by acquisition date descending.
    """
    if end_date is None:
        end_date = start_date

    bbox = _build_bbox(aoi_geojson)
    search_url = f"{stac_api_url.rstrip('/')}/search"

    params: Dict[str, Any] = {
        "collections": [SENTINEL_2_L2A_COLLECTION],
        "bbox": bbox,
        "datetime": f"{start_date}T00:00:00Z/{end_date}T23:59:59Z",
        "limit": max_items,
    }

    if cloud_cover_max is not None:
        params["filter"] = {
            "op": "<=",
            "args": [{"property": "eo:cloud_cover"}, cloud_cover_max],
        }

    logger.info("Searching STAC API: %s", search_url)
    logger.info("  bbox: %s", bbox)
    logger.info("  datetime: %s/%s", start_date, end_date)
    if cloud_cover_max is not None:
        logger.info("  cloud_cover_max: %.1f%%", cloud_cover_max)

    try:
        resp = requests.post(search_url, json=params, timeout=60)
        resp.raise_for_status()
        body = resp.json()
        features = body.get("features", [])
        logger.info("  Found %d Sentinel-2 L2A item(s)", len(features))
        for feat in features:
            props = feat.get("properties", {})
            dt = props.get("datetime", "unknown")
            cc = props.get("eo:cloud_cover", "N/A")
            logger.info(
                "    - %s | datetime=%s | cloud_cover=%.1f%%",
                feat.get("id", "?"),
                dt,
                cc if isinstance(cc, (int, float)) else 0.0,
            )
        # Sort by acquisition date descending (client-side, some STAC APIs
        # do not support server-side sorting on the "datetime" field)
        features.sort(
            key=lambda f: f.get("properties", {}).get("datetime", ""),
            reverse=True,
        )
        return features
    except requests.RequestException as exc:
        response_text = ""
        if getattr(exc, "response", None) is not None:
            try:
                response_text = exc.response.text[:2000]
            except Exception:
                response_text = ""
        if response_text:
            logger.error("STAC search failed: %s | response=%s", exc, response_text)
        else:
            logger.error("STAC search failed: %s", exc)
        raise


def _resolve_asset_href(asset: Dict[str, Any]) -> Optional[str]:
    href = asset.get("href")
    if isinstance(href, str) and href.startswith("s3://"):
        alternate = asset.get("alternate", {})
        https_href = (
            alternate.get("https", {}).get("href")
            if isinstance(alternate, dict)
            else None
        )
        if https_href:
            return https_href
    return href


def get_band_asset_urls(
    stac_item: Dict[str, Any],
    required_bands: Optional[List[str]] = None,
) -> Dict[str, str]:
    """
    Extract band asset URLs from a STAC item.

    Args:
        stac_item: STAC Feature dict returned from search.
        required_bands: List of band names (e.g. ['B02','B03','B04','B08','B11']).
                        Defaults to all known bands.

    Returns:
        Dict mapping band name -> HTTP asset URL (COG).
    """
    if required_bands is None:
        required_bands = list(BAND_ASSET_KEYS.keys())

    assets = stac_item.get("assets", {})
    urls: Dict[str, str] = {}

    for band in required_bands:
        asset = None
        for asset_key in BAND_ASSET_KEYS.get(band, (band,)):
            asset = assets.get(asset_key)
            if asset is not None:
                break

        if asset is None:
            logger.warning("Band %s not found in STAC item assets", band)
            continue

        href = _resolve_asset_href(asset)
        if href:
            urls[band] = href
            logger.debug("  Band %s -> %s", band, href)

    missing = [band for band in required_bands if band not in urls]
    if missing:
        raise KeyError(
            "Selected STAC item is missing required COG assets: "
            + ", ".join(missing)
        )
    return urls


def get_stac_item_property(stac_item: Dict[str, Any], key: str, default=None):
    """Get a property from a STAC item."""
    return stac_item.get("properties", {}).get(key, default)


def get_stac_item_datetime(stac_item: Dict[str, Any]) -> Optional[datetime]:
    """Parse the acquisition datetime from a STAC item."""
    dt_str = get_stac_item_property(stac_item, "datetime")
    if dt_str:
        try:
            return datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            pass
    return None


def get_stac_item_geometry(stac_item: Dict[str, Any]) -> Dict[str, Any]:
    """Get the GeoJSON geometry from a STAC item."""
    return stac_item.get("geometry", {})


def _aoi_tile_overlap(aoi_geojson: Optional[Dict[str, Any]], item_geom: Optional[Dict[str, Any]]) -> float:
    """Compute the fraction of the AOI covered by a STAC item's footprint (0-1)."""
    if aoi_geojson is None or item_geom is None:
        return 0.5  # neutral score when geometries are unavailable
    try:
        aoi_shape = shape(aoi_geojson)
        tile_shape = shape(item_geom)
        intersection = aoi_shape.intersection(tile_shape)
        return float(intersection.area / aoi_shape.area) if aoi_shape.area > 0 else 0.0
    except Exception:
        return 0.5


def select_best_item(
    items: List[Dict[str, Any]],
    prefer_low_cloud: bool = True,
    aoi_geojson: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Select the best STAC item from a list.

    Selection priorities:
      1. Items that cover at least 75% of the AOI (heuristic threshold).
      2. Among qualifying items, lowest cloud cover.
      3. If no item covers the AOI, fall back to lowest cloud cover overall.

    Args:
        items: List of STAC Feature dicts.
        prefer_low_cloud: If True, prefer lowest cloud cover among qualifying items.
        aoi_geojson: Optional GeoJSON Polygon dict of the AOI for coverage scoring.

    Returns:
        Best item or None if list is empty.
    """
    if not items:
        return None

    # Score each item by AOI coverage and cloud cover
    scored = []
    for item in items:
        cc = get_stac_item_property(item, "eo:cloud_cover", 100.0)
        if cc is None:
            cc = 100.0
        overlap = _aoi_tile_overlap(aoi_geojson, item.get("geometry"))
        scored.append((item, float(cc), overlap))

    if prefer_low_cloud:
        # Prefer items that cover at least 75% of the AOI
        qualifiers = [(item, cc) for item, cc, ov in scored if ov >= 0.75]
        if qualifiers:
            qualifiers.sort(key=lambda x: x[1])
            best = qualifiers[0][0]
            logger.info(
                "Selected tile %s (cloud=%.1f%%, fully covers AOI).",
                best.get("id", "?"),
                get_stac_item_property(best, "eo:cloud_cover", 100.0) or 100.0,
            )
            return best

        # Fallback: lowest cloud overall
        scored.sort(key=lambda x: x[1])
        best = scored[0][0]
        best_ov = scored[0][2]
        logger.info(
            "Selected tile %s (cloud=%.1f%%, AOI coverage=%.0f%% — no tile covers >=75%% of the AOI).",
            best.get("id", "?"),
            scored[0][1],
            best_ov * 100,
        )
        return best

    return items[0]


def format_aoi_geojson_arg(aoi_geojson: Dict[str, Any]) -> str:
    """Format a GeoJSON dict as a compact command-line string."""
    return json.dumps(aoi_geojson, separators=(",", ":"))
