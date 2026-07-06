import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, MultiLineString, MultiPoint, Point


def create_perpendicular_transects(
    baseline_geom,
    spacing_meters=100.0,
    length_meters=300.0,
    crs=None,
):
    if not isinstance(baseline_geom, LineString):
        if isinstance(baseline_geom, MultiLineString):
            baseline_geom = max(baseline_geom.geoms, key=lambda geom: geom.length)
        else:
            raise ValueError("Baseline must be a shapely LineString geometry.")

    total_length = baseline_geom.length
    distances = np.arange(0, total_length + 1e-5, spacing_meters)

    transect_lines = []
    transect_ids = []
    baseline_dists = []

    for idx, dist in enumerate(distances):
        point = baseline_geom.interpolate(dist)
        point_prev = baseline_geom.interpolate(max(0.0, dist - 1.0))
        point_next = baseline_geom.interpolate(min(total_length, dist + 1.0))

        dx = point_next.x - point_prev.x
        dy = point_next.y - point_prev.y
        norm = np.sqrt(dx**2 + dy**2)
        if norm < 1e-5:
            continue

        tx = dx / norm
        ty = dy / norm
        nx = -ty
        ny = tx
        half_len = length_meters / 2.0

        x1 = point.x + nx * half_len
        y1 = point.y + ny * half_len
        x2 = point.x - nx * half_len
        y2 = point.y - ny * half_len

        transect_lines.append(LineString([(x1, y1), (x2, y2)]))
        transect_ids.append(idx)
        baseline_dists.append(dist)

    return gpd.GeoDataFrame(
        {
            "transect_id": transect_ids,
            "baseline_dist": baseline_dists,
            "geometry": transect_lines,
        },
        crs=crs,
    )


def calculate_transect_intersections(transects_gdf, shoreline_geom):
    if shoreline_geom is None or shoreline_geom.is_empty:
        return pd.Series(index=transects_gdf["transect_id"], dtype=np.float64)

    distances = {}
    for _, row in transects_gdf.iterrows():
        transect_id = row["transect_id"]
        transect = row["geometry"]
        intersection = transect.intersection(shoreline_geom)

        if intersection.is_empty:
            distances[transect_id] = np.nan
            continue

        point = None
        if isinstance(intersection, Point):
            point = intersection
        elif isinstance(intersection, MultiPoint):
            start_point = Point(transect.coords[0])
            point = min(intersection.geoms, key=lambda geom: geom.distance(start_point))
        elif isinstance(intersection, (LineString, MultiLineString)):
            boundary = intersection.boundary
            if isinstance(boundary, Point):
                point = boundary
            elif hasattr(boundary, "geoms"):
                candidates = [geom for geom in boundary.geoms if isinstance(geom, Point)]
                if candidates:
                    start_point = Point(transect.coords[0])
                    point = min(candidates, key=lambda geom: geom.distance(start_point))

        if point is None:
            distances[transect_id] = np.nan
            continue

        start_point = Point(transect.coords[0])
        distances[transect_id] = float(start_point.distance(point))

    return pd.Series(distances)


def calculate_validation_metrics(pred_distances, ref_distances):
    pred = np.asarray(pred_distances, dtype=np.float64)
    ref = np.asarray(ref_distances, dtype=np.float64)
    valid_mask = ~np.isnan(pred) & ~np.isnan(ref)

    valid_n = int(np.sum(valid_mask))
    if valid_n == 0:
        return {
            "N": 0,
            "Mean_Bias_m": np.nan,
            "MAE_m": np.nan,
            "RMSE_m": np.nan,
            "Std_Error_m": np.nan,
            "Median_Error_m": np.nan,
            "Within_10m_Percent": 0.0,
        }

    errors = pred[valid_mask] - ref[valid_mask]
    abs_errors = np.abs(errors)

    return {
        "N": valid_n,
        "Mean_Bias_m": float(np.mean(errors)),
        "MAE_m": float(np.mean(abs_errors)),
        "RMSE_m": float(np.sqrt(np.mean(errors**2))),
        "Std_Error_m": float(np.std(errors)),
        "Median_Error_m": float(np.median(abs_errors)),
        "Within_10m_Percent": float(np.mean(abs_errors <= 10.0) * 100.0),
    }
