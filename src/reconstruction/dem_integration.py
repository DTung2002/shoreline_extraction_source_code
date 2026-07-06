"""
DEM integration for shoreline reconstruction.

This module handles:
- DEM data loading and preprocessing
- Slope computation from DEM
- Contour extraction at tide level
- Fusion of geometry with DEM constraints
"""

import numpy as np
from skimage import measure
import warnings
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.request import urlretrieve
import hashlib


DEFAULT_COPERNICUS_DEM_BASE_URL = "https://copernicus-dem-30m.s3.amazonaws.com"
DEFAULT_DEM_CACHE_DIR = Path("data/dem/cache")


def estimate_profile_pixel_size(profile):
    """
    Estimate the mean pixel size in projected map units from a raster profile.
    """
    transform = profile["transform"]
    x_size = float(np.hypot(transform.a, transform.d))
    y_size = float(np.hypot(transform.b, transform.e))
    if x_size <= 0 and y_size <= 0:
        return 10.0
    if x_size <= 0:
        return y_size
    if y_size <= 0:
        return x_size
    return 0.5 * (x_size + y_size)


def load_dem_data(dem_path, target_profile=None):
    """
    Load DEM data from a GeoTIFF file.
    
    Parameters
    ----------
    dem_path : str
        Path to DEM GeoTIFF file (SRTM or Copernicus DEM).
    target_profile : dict, optional
        Rasterio profile to match (for resampling).
    
    Returns
    -------
    tuple
        (dem_array, dem_profile) where dem_array is the elevation data
        and dem_profile is the rasterio profile.
    """
    try:
        import rasterio
        from rasterio.warp import reproject, Resampling
    except ImportError:
        raise ImportError("rasterio is required for DEM loading. Install with: pip install rasterio")
    
    with rasterio.open(dem_path) as src:
        dem_data = src.read(1)
        dem_profile = src.profile.copy()
        
        # Handle NoData values
        nodata = src.nodata
        if nodata is not None:
            dem_data = np.where(dem_data == nodata, np.nan, dem_data)
        
        # Resample if target profile is provided
        if target_profile is not None:
            dem_data, dem_profile = _resample_dem(dem_data, dem_profile, target_profile)
    
    return dem_data, dem_profile


def profile_bounds_wgs84(profile):
    """
    Compute raster bounds in WGS84 from a rasterio profile.
    """
    try:
        import rasterio
        from rasterio.transform import array_bounds
        from rasterio.warp import transform_bounds
    except ImportError:
        raise ImportError("rasterio is required for DEM loading. Install with: pip install rasterio")

    min_x, min_y, max_x, max_y = array_bounds(
        profile["height"],
        profile["width"],
        profile["transform"],
    )
    min_lon, min_lat, max_lon, max_lat = transform_bounds(
        profile["crs"],
        "EPSG:4326",
        min_x,
        min_y,
        max_x,
        max_y,
        densify_pts=21,
    )
    return {
        "min_lon": float(min(min_lon, max_lon)),
        "min_lat": float(min(min_lat, max_lat)),
        "max_lon": float(max(min_lon, max_lon)),
        "max_lat": float(max(min_lat, max_lat)),
    }


def _format_copernicus_lat(lat_floor):
    prefix = "N" if lat_floor >= 0 else "S"
    return f"{prefix}{abs(int(lat_floor)):02d}_00"


def _format_copernicus_lon(lon_floor):
    prefix = "E" if lon_floor >= 0 else "W"
    return f"{prefix}{abs(int(lon_floor)):03d}_00"


def build_copernicus_tile_name(lat_floor, lon_floor, resolution_arcsec=10):
    """
    Build a Copernicus DEM GLO-30 tile name from 1x1 degree lower-left corner.
    """
    return (
        f"Copernicus_DSM_COG_{int(resolution_arcsec)}_"
        f"{_format_copernicus_lat(lat_floor)}_{_format_copernicus_lon(lon_floor)}_DEM"
    )


def enumerate_copernicus_tiles(bounds_wgs84):
    """
    Enumerate Copernicus DEM 1x1 degree tiles intersecting bounds.
    """
    min_lon = float(bounds_wgs84["min_lon"])
    min_lat = float(bounds_wgs84["min_lat"])
    max_lon = float(bounds_wgs84["max_lon"])
    max_lat = float(bounds_wgs84["max_lat"])

    lon_start = int(np.floor(min_lon))
    lon_stop = int(np.ceil(max_lon))
    lat_start = int(np.floor(min_lat))
    lat_stop = int(np.ceil(max_lat))

    tiles = []
    for lat_floor in range(lat_start, lat_stop):
        for lon_floor in range(lon_start, lon_stop):
            tile_name = build_copernicus_tile_name(lat_floor, lon_floor)
            tiles.append(
                {
                    "tile_name": tile_name,
                    "lat_floor": lat_floor,
                    "lon_floor": lon_floor,
                    "url": f"{DEFAULT_COPERNICUS_DEM_BASE_URL}/{tile_name}/{tile_name}.tif",
                }
            )
    return tiles


def _download_copernicus_tile(tile_info, tile_cache_dir):
    """
    Download one Copernicus DEM tile into the local cache.
    """
    tile_cache_dir = Path(tile_cache_dir)
    tile_cache_dir.mkdir(parents=True, exist_ok=True)
    tile_name = tile_info["tile_name"]
    target_path = tile_cache_dir / f"{tile_name}.tif"

    if target_path.exists():
        return target_path

    try:
        urlretrieve(tile_info["url"], target_path)
        return target_path
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    except URLError:
        raise


def fetch_copernicus_dem_for_profile(
    target_profile,
    cache_dir=DEFAULT_DEM_CACHE_DIR,
    cache_key=None,
):
    """
    Download, mosaic, and cache Copernicus DEM GLO-30 for a scene profile.

    Returns
    -------
    Path or None
        Path to cached DEM GeoTIFF, or None if no intersecting tiles exist.
    """
    try:
        import rasterio
        from rasterio.merge import merge
        from rasterio.warp import reproject, Resampling
    except ImportError:
        raise ImportError("rasterio is required for DEM loading. Install with: pip install rasterio")

    bounds_wgs84 = profile_bounds_wgs84(target_profile)
    tiles = enumerate_copernicus_tiles(bounds_wgs84)
    if not tiles:
        return None

    cache_dir = Path(cache_dir)
    tile_cache_dir = cache_dir / "copernicus_tiles"
    tile_cache_dir.mkdir(parents=True, exist_ok=True)

    if cache_key is None:
        key_source = (
            f"{bounds_wgs84['min_lon']:.5f}_{bounds_wgs84['min_lat']:.5f}_"
            f"{bounds_wgs84['max_lon']:.5f}_{bounds_wgs84['max_lat']:.5f}_"
            f"{target_profile['width']}_{target_profile['height']}"
        )
        cache_key = hashlib.md5(key_source.encode("utf-8")).hexdigest()[:12]

    final_dem_path = cache_dir / f"copernicus_glo30_{cache_key}.tif"
    if final_dem_path.exists():
        return final_dem_path

    max_workers = min(4, len(tiles))
    if max_workers <= 1:
        downloaded_paths = []
        for tile in tiles:
            tile_path = _download_copernicus_tile(tile, tile_cache_dir)
            if tile_path is not None:
                downloaded_paths.append(tile_path)
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            downloaded_paths = [
                tile_path
                for tile_path in executor.map(
                    lambda tile: _download_copernicus_tile(tile, tile_cache_dir),
                    tiles,
                )
                if tile_path is not None
            ]

    if not downloaded_paths:
        warnings.warn("No Copernicus DEM tiles were available for this scene extent.")
        return None

    datasets = [rasterio.open(path) for path in downloaded_paths]
    try:
        mosaic, mosaic_transform = merge(datasets)
        src_data = mosaic[0].astype(np.float32)
        src_crs = datasets[0].crs
        src_nodata = datasets[0].nodata

        dst_profile = target_profile.copy()
        dst_profile.update(
            {
                "driver": "GTiff",
                "count": 1,
                "dtype": "float32",
                "compress": "deflate",
                "predictor": 2,
                "nodata": np.nan,
            }
        )
        dst_data = np.full((target_profile["height"], target_profile["width"]), np.nan, dtype=np.float32)
        reproject(
            source=src_data,
            destination=dst_data,
            src_transform=mosaic_transform,
            src_crs=src_crs,
            src_nodata=src_nodata,
            dst_transform=target_profile["transform"],
            dst_crs=target_profile["crs"],
            dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )

        with rasterio.open(final_dem_path, "w", **dst_profile) as dst:
            dst.write(dst_data, 1)
        return final_dem_path
    finally:
        for dataset in datasets:
            dataset.close()


def _resample_dem(dem_data, dem_profile, target_profile):
    """Resample DEM to match target profile resolution and extent."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    
    dst_shape = (target_profile['height'], target_profile['width'])
    dst_transform = target_profile['transform']
    dst_crs = target_profile['crs']
    
    # Create destination array
    dem_resampled = np.empty(dst_shape, dtype=np.float32)
    
    # Reproject and resample
    reproject(
        source=dem_data,
        destination=dem_resampled,
        src_transform=dem_profile['transform'],
        src_crs=dem_profile['crs'],
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        resampling=Resampling.bilinear
    )
    
    new_profile = dem_profile.copy()
    new_profile.update({
        'height': dst_shape[0],
        'width': dst_shape[1],
        'transform': dst_transform,
        'crs': dst_crs
    })
    
    return dem_resampled, new_profile


def compute_slope_from_dem(dem_data, cell_size=10):
    """
    Compute a shoreline-oriented slope prior from DEM data.

    The output is normalized to a 10 m shoreline-analysis pixel so the
    score stays comparable when a coarser DEM is resampled onto the
    Sentinel-2 grid.
    
    Parameters
    ----------
    dem_data : np.ndarray
        2D array of elevations.
    cell_size : float, optional
        Horizontal resolution in meters. Default is 10m (Sentinel-2).
    
    Returns
    -------
    np.ndarray
        Slope values as rise/run (dimensionless).
    """
    dem_data = np.asarray(dem_data, dtype=np.float32)
    
    # Handle NaN values - fill with nearest valid value
    if np.any(np.isnan(dem_data)):
        dem_filled = _fill_nans(dem_data)
    else:
        dem_filled = dem_data
    
    # Normalize to a 10 m reference pixel because the reconstruction module
    # operates in Sentinel-2 shoreline geometry rather than raw DEM spacing.
    normalized_cell = max(float(cell_size) / 10.0, 1.0)
    dzdy, dzdx = np.gradient(dem_filled)
    slope = np.sqrt(dzdx**2 + dzdy**2) / normalized_cell
    return slope


def _fill_nans(data):
    """Fill NaN values using nearest-neighbor interpolation."""
    from scipy.interpolate import griddata
    
    # Get coordinates of valid data
    valid_mask = ~np.isnan(data)
    if not np.any(valid_mask):
        return np.zeros_like(data)
    
    y, x = np.mgrid[:data.shape[0], :data.shape[1]]
    valid_points = np.column_stack((x[valid_mask], y[valid_mask]))
    valid_values = data[valid_mask]
    
    # Interpolate to all points
    all_points = np.column_stack((x.ravel(), y.ravel()))
    filled = griddata(valid_points, valid_values, all_points, 
                     method='nearest', fill_value=0.0)
    
    return filled.reshape(data.shape)


def extract_dem_contour(dem_data, elevation, tolerance=0.5, cell_size=10):
    """
    Extract contour line from DEM at a specific elevation.
    
    This contour represents the theoretical shoreline at the given
    water level (tide elevation).
    
    Parameters
    ----------
    dem_data : np.ndarray
        2D array of elevations.
    elevation : float
        Elevation value (tide level) at which to extract contour.
    tolerance : float, optional
        Tolerance for contour extraction. Points within this range
        of the target elevation are considered part of the contour.
    cell_size : float, optional
        Horizontal resolution in meters.
    
    Returns
    -------
    np.ndarray
        Contour line as (N, 2) array of (row, col) coordinates.
        Returns empty array if no contour is found.
    """
    dem_data = np.asarray(dem_data, dtype=np.float32)
    
    # Handle NaN values
    if np.any(np.isnan(dem_data)):
        dem_filled = _fill_nans(dem_data)
    else:
        dem_filled = dem_data
    
    # Create a binary mask where elevation is close to target
    # This helps extract the contour region
    contour_mask = np.abs(dem_filled - elevation) <= tolerance
    
    if not np.any(contour_mask):
        # Try wider tolerance
        contour_mask = np.abs(dem_filled - elevation) <= tolerance * 2
        if not np.any(contour_mask):
            return np.array([])
    
    # Extract contour using marching squares
    # Use the DEM itself as the field, contour at target elevation
    try:
        contours = measure.find_contours(dem_filled, elevation)
        
        if not contours:
            return np.array([])
        
        longest_contour = max(contours, key=len)
        return longest_contour
    
    except Exception as e:
        warnings.warn(f"Failed to extract DEM contour: {e}")
        return np.array([])


def fuse_geometry_with_dem(geometric_shoreline, dem_contour, weight=0.3, 
                           slope_data=None, slope_threshold=0.1):
    """
    Fuse geometric shoreline with DEM-derived contour.
    
    The fusion is weighted based on:
    - User-specified weight
    - Local slope (steeper = trust geometry more)
    - Distance between geometric and DEM shorelines
    
    Parameters
    ----------
    geometric_shoreline : np.ndarray
        Shoreline from geometric interpolation (N, 2).
    dem_contour : np.ndarray
        DEM-derived contour line (M, 2).
    weight : float, optional
        Base weight for DEM (0 = geometry only, 1 = DEM only).
    slope_data : np.ndarray, optional
        Slope map from DEM for adaptive weighting.
    slope_threshold : float, optional
        Slope threshold for adaptive weighting.
    
    Returns
    -------
    np.ndarray
        Fused shoreline coordinates.
    """
    if len(geometric_shoreline) == 0:
        return dem_contour if len(dem_contour) > 0 else np.array([])
    
    if len(dem_contour) == 0:
        return geometric_shoreline
    
    # Adaptive weighting based on slope
    if slope_data is not None:
        # For each point, check local slope
        adaptive_weights = np.zeros(len(geometric_shoreline))
        
        for i, point in enumerate(geometric_shoreline):
            row, col = int(round(point[0])), int(round(point[1]))
            row = np.clip(row, 0, slope_data.shape[0] - 1)
            col = np.clip(col, 0, slope_data.shape[1] - 1)
            
            local_slope = slope_data[row, col]
            
            # Steeper slope = trust geometry more (lower DEM weight)
            if local_slope > slope_threshold:
                adaptive_weights[i] = weight * 0.5  # Reduce DEM influence
            else:
                adaptive_weights[i] = weight
        
        # Fuse with adaptive weights
        fused = np.zeros_like(geometric_shoreline)
        for i, point in enumerate(geometric_shoreline):
            # Find nearest DEM contour point
            dists = np.linalg.norm(dem_contour - point, axis=1)
            nearest_idx = np.argmin(dists)
            nearest_dem = dem_contour[nearest_idx]
            
            # Cap DEM influence to keep the first version geometry-led.
            w = np.clip(adaptive_weights[i], 0, 0.8)
            fused[i] = (1 - w) * point + w * nearest_dem
        
        return fused
    else:
        # Simple uniform weighting
        fused = np.zeros_like(geometric_shoreline)
        for i, point in enumerate(geometric_shoreline):
            dists = np.linalg.norm(dem_contour - point, axis=1)
            nearest_idx = np.argmin(dists)
            nearest_dem = dem_contour[nearest_idx]
            
            w = np.clip(weight, 0, 0.8)
            fused[i] = (1 - w) * point + w * nearest_dem

        return fused


def validate_dem_contour(dem_contour, geometric_shoreline, max_distance=20):
    """
    Validate DEM contour against geometric shoreline.
    
    Returns a quality score indicating how well the DEM contour
    agrees with the geometric interpolation.
    
    Parameters
    ----------
    dem_contour : np.ndarray
        DEM-derived contour line.
    geometric_shoreline : np.ndarray
        Shoreline from geometric interpolation.
    max_distance : float, optional
        Maximum acceptable distance in pixels.
    
    Returns
    -------
    dict
        Dictionary containing:
        - 'agreement_score': Float between 0 and 1
        - 'avg_distance': Average distance between shorelines
        - 'max_deviation': Maximum deviation
        - 'valid': Boolean indicating if contour is acceptable
    """
    if len(dem_contour) == 0 or len(geometric_shoreline) == 0:
        return {
            'agreement_score': 0.0,
            'avg_distance': float('inf'),
            'max_deviation': float('inf'),
            'valid': False
        }
    
    # Compute distances from geometric shoreline to DEM contour
    distances = []
    for point in geometric_shoreline:
        dists = np.linalg.norm(dem_contour - point, axis=1)
        distances.append(np.min(dists))
    
    distances = np.array(distances)
    avg_distance = np.mean(distances)
    max_deviation = np.max(distances)
    
    # Compute agreement score (exponential decay with distance)
    agreement_score = np.exp(-avg_distance / (max_distance / 2))
    
    # Valid if average distance is within threshold
    valid = avg_distance <= max_distance
    
    return {
        'agreement_score': float(agreement_score),
        'avg_distance': float(avg_distance),
        'max_deviation': float(max_deviation),
        'valid': valid
    }


def correct_dem_for_tide(dem_data, tide_level, vertical_datum='MSL'):
    """
    Backward-compatible proxy to the tide module's DEM correction helper.
    """
    from src.reconstruction.tide import correct_dem_for_tide as _correct_dem_for_tide

    return _correct_dem_for_tide(dem_data, tide_level, vertical_datum=vertical_datum)
