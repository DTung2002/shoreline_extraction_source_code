from pathlib import Path

import geopandas as gpd
from shapely.geometry import LineString


def shorelines_to_geodataframe(shorelines, profile):
    aff = profile["transform"]
    crs = profile["crs"]

    geoms = []
    for s in shorelines:
        if len(s) < 2:
            continue
        # Convert pixel coordinates (col, row) to world coordinates (lon, lat / UTM)
        # s is (x, y) where x is col, y is row
        world_coords = [aff * (x, y) for x, y in s]
        geoms.append(LineString(world_coords))
    gdf = gpd.GeoDataFrame(geometry=geoms, crs=crs)
    return gdf


def save_shoreline(shorelines, profile, output_path):
    """
    Save extracted shoreline segments to a GeoJSON file.
    
    Parameters:
    -----------
    shorelines : list of np.ndarray
        List of coordinate arrays (x, y) in pixel coordinates.
    profile : dict
        Rasterio profile containing the affine transform and CRS.
    output_path : str or Path
        Path to save the GeoJSON file.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    gdf = shorelines_to_geodataframe(shorelines, profile)
    if gdf.empty:
        print("Warning: No shoreline segments to save.")
        return gdf

    gdf.to_file(output_path, driver="GeoJSON")
    return gdf
