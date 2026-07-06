from shapely.geometry import LineString, MultiLineString, Polygon, MultiPolygon


def _normalize_geometry(geometry):
    if isinstance(geometry, (LineString, MultiLineString)):
        return geometry
    if isinstance(geometry, (Polygon, MultiPolygon)):
        return geometry.boundary
    raise ValueError("Target geometry must be a LineString or MultiLineString")


def hausdorff_distance(pred, target):
    """Compute symmetric Hausdorff distance between two line geometries."""
    pred = _normalize_geometry(pred)
    target = _normalize_geometry(target)
    return pred.hausdorff_distance(target)


def buffer_score(pred, target, distance):
    """Score how much the prediction falls within a buffer around target."""
    pred = _normalize_geometry(pred)
    target = _normalize_geometry(target)

    buffer_geom = target.buffer(distance)
    intersection = pred.intersection(buffer_geom)
    if pred.length == 0:
        return 0.0
    return (intersection.length / pred.length) * 100

def recall_score(pred, target, distance):
    """Score how much of the target falls within a buffer around prediction (in %)."""
    pred = _normalize_geometry(pred)
    target = _normalize_geometry(target)

    buffer_geom = pred.buffer(distance)
    intersection = target.intersection(buffer_geom)
    if target.length == 0:
        return 0.0
    return (intersection.length / target.length) * 100

