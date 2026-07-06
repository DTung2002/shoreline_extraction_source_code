import numpy as np
from shapely.geometry import LineString, MultiLineString
from scipy.ndimage import gaussian_filter1d

from src.reconstruction.dem_integration import estimate_profile_pixel_size


def _to_primary_line(line):
    if line is None:
        return None

    if isinstance(line, MultiLineString):
        if not line.geoms:
            return None
        return max(line.geoms, key=lambda geom: geom.length)

    return line


def densify_line(line, factor=7):
    line = _to_primary_line(line)
    if line is None:
        return None

    coords = np.array(line.coords)
    new_coords = []

    for i in range(len(coords) - 1):
        p0, p1 = coords[i], coords[i + 1]
        for t in np.linspace(0, 1, factor):
            new_coords.append(p0 * (1 - t) + p1 * t)

    return LineString(new_coords)


def densify(line, factor=7):
    """Densify a LineString by interpolating points between existing coordinates."""
    coords = np.array(line.coords)
    new_coords = []

    for i in range(len(coords) - 1):
        p0, p1 = coords[i], coords[i + 1]
        for t in np.linspace(0, 1, factor):
            new_coords.append(p0 * (1 - t) + p1 * t)

    return np.array(new_coords)


def smooth_line(line, tolerance=2.0, sigma=2.0):
    """
    Proper shoreline smoothing:
    - simplify (remove small noise)
    - gaussian smoothing (remove jagged edges)
    """
    if line is None:
        return None

    simplified = _to_primary_line(line.simplify(tolerance))
    if simplified is None:
        return None

    coords = np.array(simplified.coords)
    if len(coords) < 5:
        return simplified

    x = gaussian_filter1d(coords[:, 0], sigma=sigma)
    y = gaussian_filter1d(coords[:, 1], sigma=sigma)
    x[0], x[-1] = coords[0, 0], coords[-1, 0]
    y[0], y[-1] = coords[0, 1], coords[-1, 1]
    smooth = LineString(np.column_stack([x, y]))
    return smooth


def _deduplicate_consecutive_coords(coords):
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 2:
        return coords

    keep = np.ones(coords.shape[0], dtype=bool)
    keep[1:] = np.any(np.abs(np.diff(coords, axis=0)) > 1e-6, axis=1)
    return coords[keep]


def smooth_segment_coords(coords, sigma=1.25, preserve_endpoints=True):
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 5 or sigma <= 0:
        return coords.copy()

    x = gaussian_filter1d(coords[:, 0], sigma=float(sigma), mode="nearest")
    y = gaussian_filter1d(coords[:, 1], sigma=float(sigma), mode="nearest")
    smoothed = np.column_stack([x, y]).astype(np.float32)
    if preserve_endpoints:
        smoothed[0] = coords[0]
        smoothed[-1] = coords[-1]
    return smoothed


def simplify_segment_coords(coords, tolerance_px=1.5):
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 3 or tolerance_px <= 0:
        return coords.copy()

    simplified = _to_primary_line(LineString(coords).simplify(float(tolerance_px), preserve_topology=False))
    if simplified is None:
        return coords.copy()

    simplified_coords = np.asarray(simplified.coords, dtype=np.float32)
    if simplified_coords.ndim != 2 or simplified_coords.shape[0] < 2:
        return coords.copy()

    simplified_coords[0] = coords[0]
    simplified_coords[-1] = coords[-1]
    return _deduplicate_consecutive_coords(simplified_coords)


def _endpoint_tangent(coords, at_start=False, lookahead=8):
    coords = np.asarray(coords, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 2:
        return np.zeros(2, dtype=np.float32)

    if at_start:
        end_idx = min(coords.shape[0] - 1, max(1, int(lookahead)))
        tangent = coords[end_idx] - coords[0]
    else:
        start_idx = max(0, coords.shape[0] - 1 - max(1, int(lookahead)))
        tangent = coords[-1] - coords[start_idx]

    norm = float(np.linalg.norm(tangent))
    if norm < 1e-6:
        return np.zeros(2, dtype=np.float32)
    return tangent / norm


def _angle_between_deg(vec_a, vec_b):
    vec_a = np.asarray(vec_a, dtype=np.float32)
    vec_b = np.asarray(vec_b, dtype=np.float32)
    norm_a = float(np.linalg.norm(vec_a))
    norm_b = float(np.linalg.norm(vec_b))
    if norm_a < 1e-6 or norm_b < 1e-6:
        return 180.0
    cos_theta = float(np.clip(np.dot(vec_a, vec_b) / (norm_a * norm_b), -1.0, 1.0))
    return float(np.degrees(np.arccos(cos_theta)))


def _sample_mask_ratio_along_segment(mask, p0, p1, step_px=1.0):
    mask = np.asarray(mask, dtype=bool)
    if mask.size == 0:
        return 0.0

    p0 = np.asarray(p0, dtype=np.float32)
    p1 = np.asarray(p1, dtype=np.float32)
    distance = float(np.linalg.norm(p1 - p0))
    num_samples = max(2, int(np.ceil(distance / max(float(step_px), 1e-3))) + 1)
    xs = np.linspace(p0[0], p1[0], num_samples)
    ys = np.linspace(p0[1], p1[1], num_samples)
    cols = np.clip(np.rint(xs).astype(int), 0, mask.shape[1] - 1)
    rows = np.clip(np.rint(ys).astype(int), 0, mask.shape[0] - 1)
    return float(np.mean(mask[rows, cols]))


def _orient_segments_for_merge(seg_a, seg_b, mode):
    if mode == "end_start":
        return seg_a, seg_b
    if mode == "end_end":
        return seg_a, seg_b[::-1].copy()
    if mode == "start_start":
        return seg_a[::-1].copy(), seg_b
    if mode == "start_end":
        return seg_a[::-1].copy(), seg_b[::-1].copy()
    raise ValueError(f"Unsupported merge mode: {mode}")


def _bridgeable_merge_candidate(
    seg_a,
    seg_b,
    cloud_mask,
    max_gap_px,
    max_join_angle_deg,
    min_cloud_bridge_ratio,
    bridge_step_px,
):
    candidates = (
        ("end_start", seg_a[-1], seg_b[0]),
        ("end_end", seg_a[-1], seg_b[-1]),
        ("start_start", seg_a[0], seg_b[0]),
        ("start_end", seg_a[0], seg_b[-1]),
    )

    best = None
    for mode, point_a, point_b in candidates:
        gap_px = float(np.linalg.norm(np.asarray(point_b) - np.asarray(point_a)))
        if gap_px > max_gap_px:
            continue

        oriented_a, oriented_b = _orient_segments_for_merge(seg_a, seg_b, mode)
        connection = oriented_b[0] - oriented_a[-1]
        tangent_a = _endpoint_tangent(oriented_a, at_start=False)
        tangent_b = _endpoint_tangent(oriented_b, at_start=True)
        angle_a = _angle_between_deg(tangent_a, connection)
        angle_b = _angle_between_deg(tangent_b, connection)
        if angle_a > max_join_angle_deg or angle_b > max_join_angle_deg:
            continue

        cloud_ratio = 0.0
        if cloud_mask is not None:
            cloud_ratio = _sample_mask_ratio_along_segment(
                cloud_mask,
                oriented_a[-1],
                oriented_b[0],
                step_px=bridge_step_px,
            )
            if cloud_ratio < min_cloud_bridge_ratio:
                continue

        score = (gap_px, angle_a + angle_b, -cloud_ratio)
        if best is None or score < best["score"]:
            best = {
                "score": score,
                "gap_px": gap_px,
                "cloud_ratio": cloud_ratio,
                "seg_a": oriented_a,
                "seg_b": oriented_b,
            }
    return best


def _merge_oriented_segments(seg_a, seg_b, bridge_step_px=1.0):
    seg_a = np.asarray(seg_a, dtype=np.float32)
    seg_b = np.asarray(seg_b, dtype=np.float32)
    if seg_a.ndim != 2 or seg_b.ndim != 2 or seg_a.shape[0] < 2 or seg_b.shape[0] < 2:
        raise ValueError("Segments must each contain at least two points.")

    gap_px = float(np.linalg.norm(seg_b[0] - seg_a[-1]))
    num_bridge = max(0, int(np.ceil(gap_px / max(float(bridge_step_px), 1e-3))) - 1)
    bridge = []
    if num_bridge > 0:
        for t in np.linspace(0.0, 1.0, num_bridge + 2)[1:-1]:
            bridge.append(seg_a[-1] * (1.0 - t) + seg_b[0] * t)

    pieces = [seg_a]
    if bridge:
        pieces.append(np.asarray(bridge, dtype=np.float32))
    pieces.append(seg_b)
    return _deduplicate_consecutive_coords(np.vstack(pieces))


def refine_shorelines(
    shorelines,
    profile=None,
    cloud_mask=None,
    simplify_tolerance_px=1.5,
    smoothing_sigma=1.25,
    min_points=16,
    min_output_points=8,
    max_join_gap_m=180.0,
    max_join_angle_deg=75.0,
    min_cloud_bridge_ratio=0.25,
    bridge_step_px=1.0,
):
    refined = [
        _deduplicate_consecutive_coords(np.asarray(segment, dtype=np.float32))
        for segment in (shorelines or [])
        if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
    ]
    metadata = {
        "applied": False,
        "reason": None,
        "input_segments": len(refined),
        "output_segments": len(refined),
        "merged_pairs": 0,
        "smoothed_segments": 0,
        "dropped_short_output_segments": 0,
        "mean_cloud_bridge_ratio": 0.0,
        "simplify_tolerance_px": float(simplify_tolerance_px),
        "smoothing_sigma": float(smoothing_sigma),
        "min_output_points": int(max(min_output_points, 2)),
        "max_join_gap_m": float(max_join_gap_m),
    }

    if not refined:
        metadata["reason"] = "No shoreline segments available for refinement."
        return {"shorelines": [], "metadata": metadata}

    pixel_size_m = estimate_profile_pixel_size(profile) if profile is not None else 1.0
    max_gap_px = max(float(max_join_gap_m) / max(pixel_size_m, 1e-6), 0.0)
    cloud_ratios = []

    merged_any = True
    while merged_any and len(refined) > 1 and max_gap_px > 0:
        merged_any = False
        best_candidate = None
        best_pair = None
        for idx_a in range(len(refined)):
            for idx_b in range(idx_a + 1, len(refined)):
                candidate = _bridgeable_merge_candidate(
                    refined[idx_a],
                    refined[idx_b],
                    cloud_mask=cloud_mask,
                    max_gap_px=max_gap_px,
                    max_join_angle_deg=float(max_join_angle_deg),
                    min_cloud_bridge_ratio=float(min_cloud_bridge_ratio),
                    bridge_step_px=float(bridge_step_px),
                )
                if candidate is None:
                    continue
                if best_candidate is None or candidate["score"] < best_candidate["score"]:
                    best_candidate = candidate
                    best_pair = (idx_a, idx_b)

        if best_candidate is None:
            break

        idx_a, idx_b = best_pair
        merged = _merge_oriented_segments(
            best_candidate["seg_a"],
            best_candidate["seg_b"],
            bridge_step_px=bridge_step_px,
        )
        refined = [
            refined[idx]
            for idx in range(len(refined))
            if idx not in (idx_a, idx_b)
        ] + [merged]
        metadata["merged_pairs"] += 1
        cloud_ratios.append(best_candidate["cloud_ratio"])
        merged_any = True

    output_segments = []
    for segment in refined:
        updated = segment.copy()
        transformed = False
        if updated.shape[0] >= max(int(min_points), 2):
            simplified = simplify_segment_coords(updated, tolerance_px=simplify_tolerance_px)
            smoothed = smooth_segment_coords(simplified, sigma=smoothing_sigma, preserve_endpoints=True)
            updated = _deduplicate_consecutive_coords(smoothed)
            metadata["smoothed_segments"] += 1
            transformed = True

        required_output_points = max(int(min_output_points), 2) if transformed else 2
        if updated.shape[0] >= required_output_points:
            output_segments.append(updated.astype(np.float32))
        else:
            metadata["dropped_short_output_segments"] += 1

    output_segments.sort(key=lambda item: len(item), reverse=True)
    metadata["output_segments"] = len(output_segments)
    if cloud_ratios:
        metadata["mean_cloud_bridge_ratio"] = float(np.mean(cloud_ratios))

    if metadata["merged_pairs"] > 0 or metadata["smoothed_segments"] > 0:
        metadata["applied"] = True
    else:
        metadata["reason"] = "No shoreline segments met the merge/smoothing criteria."

    return {"shorelines": output_segments, "metadata": metadata}
