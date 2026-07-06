import numpy as np
import rasterio
from rasterio.warp import transform_geom
from rasterio.windows import from_bounds
from shapely.geometry import shape

def calculate_crop_window(geojson_aoi, src_profile):
    """
    Calculate the pixel window (CROP_WINDOW) for a given GeoJSON AOI
    and a raster source profile.
    
    Args:
        geojson_aoi (dict): GeoJSON geometry (e.g., a Polygon).
        src_profile (dict): Rasterio profile of the source image.
        
    Returns:
        tuple: (x, y, width, height) in pixels.
    """
    # Transform geojson to the product's CRS
    geom_utm = transform_geom("EPSG:4326", src_profile['crs'], geojson_aoi)
    
    # Get bounding box in UTM
    # Handle both dict and shapely geometry
    if isinstance(geom_utm, dict):
        coords = geom_utm['coordinates'][0]
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        min_x, min_y, max_x, max_y = min(xs), min(ys), max(xs), max(ys)
    else:
        min_x, min_y, max_x, max_y = geom_utm.bounds
    
    # Convert to window
    window = from_bounds(min_x, min_y, max_x, max_y, src_profile['transform'])
    
    # Round to integers and ensure they are within bounds
    col_start = int(max(0, window.col_off))
    row_start = int(max(0, window.row_off))
    width = int(min(src_profile['width'] - col_start, window.width))
    height = int(min(src_profile['height'] - row_start, window.height))
    
    return (col_start, row_start, width, height)
