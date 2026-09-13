"""
Integration helpers for using reconstruction inside the water-detection pipeline.
"""

import numpy as np
import warnings
from skimage import morphology

from src.config.config import DEFAULT_CLOUD_EXCLUSION_BUFFER_PX
from src.reconstruction.reconstructor import ShorelineReconstructor, reconstruct_shoreline
from src.reconstruction.spatial_inpainting import inpaint_water_score


MAX_RECONSTRUCTED_SEGMENTS_FACTOR = 4
MIN_RECONSTRUCTED_SEGMENTS_LIMIT = 24
MIN_RECONSTRUCTED_SEGMENT_POINTS = 8
MIN_RECONSTRUCTED_SEGMENT_SHARE = 0.02
MAX_RECONSTRUCTED_SEGMENT_COVERAGE = 0.95
SEVERE_RECONSTRUCTION_REASON_TOKENS = (
    "DEM contour mismatch",
    "Insufficient geometric support",
    "Failed",
)


def _split_shoreline_outside_mask(shoreline, mask):
    shoreline = np.asarray(shoreline, dtype=np.float32)
    mask = np.asarray(mask, dtype=bool)

    if shoreline.ndim != 2 or shoreline.shape[0] < 2 or not np.any(mask):
        return [shoreline] if shoreline.ndim == 2 and shoreline.shape[0] >= 2 else []

    cols = np.clip(np.rint(shoreline[:, 0]).astype(int), 0, mask.shape[1] - 1)
    rows = np.clip(np.rint(shoreline[:, 1]).astype(int), 0, mask.shape[0] - 1)
    keep = ~mask[rows, cols]

    runs = np.where(np.diff(np.r_[0, keep.astype(np.int8), 0]) != 0)[0].reshape(-1, 2)
    segments = []
    for start, end in runs:
        segment = shoreline[start:end]
        if segment.shape[0] >= 2:
            segments.append(segment)
    return segments


def _merge_reconstructed_shorelines(base_shorelines, reconstructed_shorelines, replacement_mask, mask_buffer=4):
    replacement_mask = np.asarray(replacement_mask, dtype=bool)
    if np.any(replacement_mask):
        replacement_mask = morphology.dilation(
            replacement_mask,
            morphology.disk(max(0, int(mask_buffer))),
        )

    merged = []
    for shoreline in base_shorelines or []:
        merged.extend(_split_shoreline_outside_mask(shoreline, replacement_mask))

    for shoreline in reconstructed_shorelines or []:
        shoreline = np.asarray(shoreline, dtype=np.float32)
        if shoreline.ndim == 2 and shoreline.shape[0] >= 2:
            merged.append(shoreline)

    if not merged:
        merged = [
            np.asarray(shoreline, dtype=np.float32)
            for shoreline in (base_shorelines or [])
            if np.asarray(shoreline).ndim == 2 and np.asarray(shoreline).shape[0] >= 2
        ]

    merged.sort(key=lambda item: len(item), reverse=True)
    return merged


def _cloud_exclusion_mask(scene_inputs, allow_mask=None):
    water_score = np.asarray(scene_inputs["water_score"])
    clear_mask = np.asarray(
        scene_inputs.get("clear_mask", np.ones_like(water_score, dtype=bool)),
        dtype=bool,
    )
    nodata_mask = np.asarray(
        scene_inputs.get("nodata_mask", np.zeros_like(water_score, dtype=bool)),
        dtype=bool,
    )
    exclusion_mask = (~clear_mask) | nodata_mask
    if allow_mask is not None:
        exclusion_mask &= ~np.asarray(allow_mask, dtype=bool)
    return exclusion_mask


def _has_severe_reconstruction_reasons(confidence):
    reasons = list(
        confidence.get("severe_flags")
        or confidence.get("reasons")
        or confidence.get("flags")
        or []
    )
    return any(
        token in reason
        for reason in reasons
        for token in SEVERE_RECONSTRUCTION_REASON_TOKENS
    )


def _prepare_reconstructed_shorelines(reconstructed_shorelines, max_segments):
    segments = []
    for shoreline in reconstructed_shorelines or []:
        shoreline = np.asarray(shoreline, dtype=np.float32)
        if shoreline.ndim == 2 and shoreline.shape[0] >= 2:
            segments.append(shoreline)

    if not segments:
        return [], {
            "input_segments": 0,
            "kept_segments": 0,
            "dropped_segments": 0,
            "dropped_short_segments": 0,
            "truncated": False,
            "coverage": 0.0,
        }

    total_points = sum(int(segment.shape[0]) for segment in segments)
    min_points = max(
        MIN_RECONSTRUCTED_SEGMENT_POINTS,
        int(np.ceil(total_points * MIN_RECONSTRUCTED_SEGMENT_SHARE / max(len(segments), 1))),
    )
    filtered = [segment for segment in segments if int(segment.shape[0]) >= min_points]
    dropped_short_segments = len(segments) - len(filtered)

    if not filtered:
        return [], {
            "input_segments": len(segments),
            "kept_segments": 0,
            "dropped_segments": len(segments),
            "dropped_short_segments": dropped_short_segments,
            "truncated": False,
            "coverage": 0.0,
        }

    filtered.sort(key=lambda item: item.shape[0], reverse=True)
    kept = list(filtered)
    coverage = 1.0
    truncated = False

    return kept, {
        "input_segments": len(segments),
        "kept_segments": len(kept),
        "dropped_segments": len(segments) - len(kept),
        "dropped_short_segments": dropped_short_segments,
        "truncated": truncated,
        "coverage": float(coverage),
        "segment_limit_hint": int(max_segments),
    }


def _should_use_reconstruction(base_shorelines, updated_inputs):
    if not updated_inputs.get("reconstruction_applied", False):
        return False, updated_inputs.get("reconstruction_fallback_reason")

    reconstructed = list(updated_inputs.get("reconstructed_shorelines", []))
    if not reconstructed:
        return False, "No reconstructed shoreline segments were produced."

    base_count = len(base_shorelines or [])
    max_segments = max(
        MIN_RECONSTRUCTED_SEGMENTS_LIMIT,
        base_count * MAX_RECONSTRUCTED_SEGMENTS_FACTOR,
    )
    prepared_reconstructed, segment_stats = _prepare_reconstructed_shorelines(
        reconstructed,
        max_segments=max_segments,
    )
    updated_inputs["reconstructed_shorelines"] = prepared_reconstructed
    updated_inputs["reconstruction_segment_filtering"] = segment_stats

    if not prepared_reconstructed:
        return False, "No stable reconstructed shoreline segments remained after filtering."

    confidence = dict(updated_inputs.get("reconstruction_confidence") or {})
    if confidence.get("high_uncertainty", False) and _has_severe_reconstruction_reasons(confidence):
        reasons = list(
            confidence.get("severe_flags")
            or confidence.get("reasons")
            or confidence.get("flags")
            or []
        )
        updated_inputs["reconstruction_warning_reason"] = (
            "; ".join(reasons) if reasons else "severe consistency flags"
        )

    return True, None


def _build_reconstruction_decision(
    use_reconstruction,
    fallback_reason,
    updated_inputs,
    reconstruction_generated,
):
    confidence = dict(updated_inputs.get("reconstruction_confidence") or {})
    return {
        "used_reconstruction": bool(use_reconstruction),
        "reconstruction_generated": bool(reconstruction_generated),
        "fallback_reason": fallback_reason,
        "high_uncertainty": bool(confidence.get("high_uncertainty", False)),
        "severe_reasons": list(confidence.get("severe_flags") or []),
        "reasons": list(
            confidence.get("reasons")
            or confidence.get("severe_flags")
            or confidence.get("flags")
            or []
        ),
    }


def apply_cloud_reconstruction(scene_inputs, timestamp, location, dem_path=None, config=None):
    """
    Apply cloud reconstruction to scene-level water-detection outputs.
    """
    config = dict(config or {})
    interpolation_method = config.get('interpolation_method', 'cubic_spline')
    dem_weight = config.get('dem_weight', 0.3)
    tide_method = config.get('tide_method', 'pyTMD')

    water_score_map = scene_inputs.get('water_score')
    clear_mask = scene_inputs.get('clear_mask')
    profile = scene_inputs.get('profile')
    dem_data = scene_inputs.get('dem_data')
    dem_profile = scene_inputs.get('dem_profile')
    slope_data = scene_inputs.get('slope')

    if water_score_map is None or clear_mask is None:
        warnings.warn("Missing water_score or clear_mask in scene_inputs. Skipping reconstruction.")
        scene_inputs['reconstruction_applied'] = False
        return scene_inputs

    if np.all(clear_mask):
        scene_inputs['water_score_reconstructed'] = np.asarray(water_score_map, dtype=np.float32).copy()
        scene_inputs['reconstruction_confidence'] = {
            'confidence': 1.0,
            'components': {'gap': 1.0, 'geometry': 1.0, 'dem': 1.0, 'tide': 1.0, 'slope': 1.0},
            'flags': [],
            'weights_used': {},
            'high_uncertainty': False,
            'reasons': [],
        }
        scene_inputs['reconstruction_zone_mask'] = np.zeros_like(clear_mask, dtype=bool)
        scene_inputs['reconstructed_shorelines'] = []
        scene_inputs['reconstruction_gap_info'] = {
            'gap_mask': np.zeros_like(clear_mask, dtype=bool),
            'gap_regions': [],
            'gap_sizes': np.array([]),
            'shoreline_endpoints': [],
        }
        scene_inputs['reconstruction_applied'] = False
        return scene_inputs

    water_mask = np.asarray(water_score_map, dtype=np.float32) >= 0.5

    try:
        result = reconstruct_shoreline(
            water_mask=water_mask,
            clear_mask=clear_mask,
            timestamp=timestamp,
            location=location,
            dem_path=dem_path,
            tide_method=tide_method,
            interpolation_method=interpolation_method,
            dem_weight=dem_weight,
            dem_data=dem_data,
            dem_profile=dem_profile,
            slope_data=slope_data,
            profile=profile,
        )

        gap_info = result.get('gap_info', {})
        gap_mask = np.asarray(gap_info.get('gap_mask', np.zeros_like(clear_mask, dtype=bool)), dtype=bool)
        reconstruction_zone_mask = np.asarray(
            result.get('reconstruction_zone_mask', gap_mask),
            dtype=bool,
        )
        water_score_reconstruction_mask = reconstruction_zone_mask | (~np.asarray(clear_mask, dtype=bool))
        reconstructed_water_score = inpaint_water_score(
            water_score_map,
            water_score_reconstruction_mask,
            result['reconstructed_water_mask'],
            honor_reconstructed_mask=True,
        )

        scene_inputs['water_score_reconstructed'] = reconstructed_water_score
        scene_inputs['reconstruction_confidence'] = result['confidence']
        scene_inputs['reconstruction_zone_mask'] = reconstruction_zone_mask
        scene_inputs['reconstructed_shorelines'] = list(result.get('reconstructed_shorelines', []))
        scene_inputs['reconstruction_gap_info'] = gap_info
        scene_inputs['reconstruction_applied'] = result.get(
            'reconstruction_applied',
            bool(np.any(reconstruction_zone_mask)),
        )
        scene_inputs['reconstruction_report'] = result.get('report', '')
        scene_inputs['water_mask_reconstructed'] = result['reconstructed_water_mask']
    except Exception as exc:
        warnings.warn(f"Cloud reconstruction failed: {exc}. Using original water_score map.")
        scene_inputs['water_score_reconstructed'] = np.asarray(water_score_map, dtype=np.float32).copy()
        scene_inputs['reconstruction_confidence'] = {
            'confidence': 0.0,
            'components': {'gap': 0.0, 'geometry': 0.0, 'dem': 0.0, 'tide': 0.0, 'slope': 0.0},
            'flags': [str(exc)],
            'weights_used': {},
            'high_uncertainty': True,
            'reasons': [str(exc)],
        }
        scene_inputs['reconstruction_zone_mask'] = np.zeros_like(clear_mask, dtype=bool)
        scene_inputs['reconstructed_shorelines'] = []
        scene_inputs['reconstruction_gap_info'] = {
            'gap_mask': np.zeros_like(clear_mask, dtype=bool),
            'gap_regions': [],
            'gap_sizes': np.array([]),
            'shoreline_endpoints': [],
        }
        scene_inputs['reconstruction_applied'] = False
        scene_inputs['reconstruction_error'] = str(exc)

    return scene_inputs


def reconstruct_and_extract_shoreline(
    scene_inputs,
    timestamp,
    location,
    dem_path=None,
    config=None,
    shoreline_config=None,
    base_shorelines=None,
):
    """
    Apply reconstruction and then extract shoreline vectors from the result.
    """
    from src.shoreline.levelset import extract_shoreline

    updated_inputs = apply_cloud_reconstruction(
        scene_inputs=scene_inputs,
        timestamp=timestamp,
        location=location,
        dem_path=dem_path,
        config=config,
    )

    shoreline_config = dict(shoreline_config or {})
    base_result = list(base_shorelines or [])
    if not base_result:
        base_result = extract_shoreline(
            scene_inputs['water_score'],
            land_mask=scene_inputs.get('land_mask'),
            exclusion_mask=_cloud_exclusion_mask(scene_inputs),
            exclusion_buffer_px=DEFAULT_CLOUD_EXCLUSION_BUFFER_PX,
            **shoreline_config,
        )

    reconstruction_generated = bool(updated_inputs.get("reconstruction_applied", False))
    use_reconstruction, fallback_reason = _should_use_reconstruction(base_result, updated_inputs)
    if use_reconstruction:
        water_score_map = updated_inputs.get('water_score_reconstructed', scene_inputs['water_score'])
        reconstruction_shoreline_config = dict(shoreline_config)
        reconstruction_shoreline_config.setdefault("support_gap_max_points", 12000)
        shorelines = extract_shoreline(
            water_score_map,
            land_mask=scene_inputs.get('land_mask'),
            exclusion_mask=_cloud_exclusion_mask(
                scene_inputs,
                allow_mask=updated_inputs.get(
                    'reconstruction_zone_mask',
                    np.zeros_like(scene_inputs['water_score'], dtype=bool),
                ),
            ),
            exclusion_buffer_px=DEFAULT_CLOUD_EXCLUSION_BUFFER_PX,
            **reconstruction_shoreline_config,
        )
        if not shorelines:
            shorelines = _merge_reconstructed_shorelines(
                base_result,
                updated_inputs.get('reconstructed_shorelines', []),
                updated_inputs.get('reconstruction_zone_mask', np.zeros_like(scene_inputs['water_score'], dtype=bool)),
            )
        warning_reason = updated_inputs.get("reconstruction_warning_reason")
        if warning_reason:
            report = updated_inputs.get('reconstruction_report', '')
            warning_note = f"Accepted high-uncertainty reconstruction: {warning_reason}"
            if warning_note not in report:
                updated_inputs['reconstruction_report'] = (
                    f"{report}\n{warning_note}" if report else warning_note
                )
    else:
        water_score_map = scene_inputs['water_score']
        shorelines = base_result
        updated_inputs['reconstruction_applied'] = False
        if fallback_reason:
            updated_inputs['reconstruction_fallback_reason'] = fallback_reason
            report = updated_inputs.get('reconstruction_report', '')
            fallback_note = f"Fallback to baseline shoreline: {fallback_reason}"
            if fallback_note not in report:
                updated_inputs['reconstruction_report'] = (
                    f"{report}\n{fallback_note}" if report else fallback_note
                )
    decision = _build_reconstruction_decision(
        use_reconstruction,
        fallback_reason,
        updated_inputs,
        reconstruction_generated,
    )

    return {
        'shorelines': shorelines,
        'reconstruction': updated_inputs.get('reconstruction_confidence', {}),
        'reconstruction_applied': updated_inputs.get('reconstruction_applied', False),
        'reconstruction_decision': decision,
        'report': updated_inputs.get('reconstruction_report', ''),
        'water_score_map_used': water_score_map,
        'reconstruction_fallback_reason': updated_inputs.get('reconstruction_fallback_reason'),
        'reconstruction_segment_filtering': updated_inputs.get('reconstruction_segment_filtering'),
        'reconstruction_zone_mask': updated_inputs.get(
            'reconstruction_zone_mask',
            np.zeros_like(scene_inputs['water_score'], dtype=bool),
        ),
        'reconstruction_gap_info': updated_inputs.get('reconstruction_gap_info'),
    }


def create_reconstruction_workflow(dem_path=None, default_config=None):
    """
    Create a reusable reconstruction workflow with a pre-filled DEM path/config.
    """
    default_config = dict(default_config or {})

    def workflow(scene_inputs, timestamp, location, override_config=None):
        config = {**default_config, **(override_config or {})}
        return apply_cloud_reconstruction(
            scene_inputs=scene_inputs,
            timestamp=timestamp,
            location=location,
            dem_path=dem_path,
            config=config,
        )

    return workflow


RECONSTRUCTION_PRESETS = {
    'fast': {
        'interpolation_method': 'linear',
        'dem_weight': 0.0,
        'tide_method': 'static',
        'description': 'Fast reconstruction without DEM/tide constraints',
    },
    'balanced': {
        'interpolation_method': 'cubic_spline',
        'dem_weight': 0.3,
        'tide_method': 'pyTMD',
        'description': 'Balanced reconstruction with moderate DEM influence',
    },
    'precise': {
        'interpolation_method': 'cubic_spline',
        'dem_weight': 0.5,
        'tide_method': 'pyTMD',
        'description': 'Precise reconstruction with strong DEM/tide constraints',
    },
    'dem_only': {
        'interpolation_method': 'linear',
        'dem_weight': 1.0,
        'tide_method': 'pyTMD',
        'description': 'Strong DEM prior with geometry preserved for gap topology',
    },
}


def get_preset_config(preset_name):
    """
    Return a copy of a predefined reconstruction configuration.
    """
    if preset_name not in RECONSTRUCTION_PRESETS:
        raise ValueError(
            f"Unknown preset: {preset_name}. Available presets: {list(RECONSTRUCTION_PRESETS.keys())}"
        )
    return RECONSTRUCTION_PRESETS[preset_name].copy()


def check_reconstruction_requirements(dem_path=None):
    """
    Check whether core and optional reconstruction dependencies are available.
    """
    missing = []
    warnings_list = []

    for module_name, package_name in (
        ('numpy', 'numpy'),
        ('scipy', 'scipy'),
        ('skimage', 'scikit-image'),
    ):
        try:
            __import__(module_name)
        except ImportError:
            missing.append(package_name)

    try:
        import cv2  # noqa: F401
    except ImportError:
        warnings_list.append(
            "OpenCV not available; reconstruction will use slower nearest-neighbor inpainting."
        )

    try:
        import pyTMD  # noqa: F401
    except ImportError:
        warnings_list.append(
            "pyTMD not available; tide prediction will fall back to the simplified harmonic model. "
            "Sync the environment with `python -m pip install -r requirements.txt` or "
            "`conda install -c conda-forge pytmd`."
        )

    if dem_path is not None:
        try:
            import rasterio

            with rasterio.open(dem_path):
                pass
        except Exception as exc:
            warnings_list.append(f"DEM file could not be loaded from {dem_path}: {exc}")

    return {
        'ready': len(missing) == 0,
        'missing': missing,
        'warnings': warnings_list,
    }
