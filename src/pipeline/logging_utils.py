import logging
from pathlib import Path

import numpy as np

from src.reconstruction.workflow import check_reconstruction_requirements


LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_runtime_logging(logger_name, level="INFO", log_file=None):
    """
    Configure console/file logging and route warnings through logging.
    """
    resolved_level = getattr(logging, str(level).upper(), logging.INFO)
    handlers = [logging.StreamHandler()]

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path, mode="w", encoding="utf-8"))

    logging.basicConfig(
        level=resolved_level,
        format=LOG_FORMAT,
        datefmt=LOG_DATE_FORMAT,
        handlers=handlers,
        force=True,
    )
    logging.captureWarnings(True)
    return logging.getLogger(logger_name)


def log_scene_summary(logger, scene_inputs):
    """
    Emit a compact summary of the loaded scene arrays.
    """
    profile = scene_inputs.get("profile", {})
    width = profile.get("width", "unknown")
    height = profile.get("height", "unknown")
    crs = profile.get("crs", "unknown")

    def _percent(mask):
        if mask is None:
            return None
        mask = np.asarray(mask, dtype=bool)
        if mask.size == 0:
            return 0.0
        return float(mask.mean() * 100.0)

    clear_pct = _percent(scene_inputs.get("clear_mask"))
    land_pct = _percent(scene_inputs.get("land_mask"))
    nodata_pct = _percent(scene_inputs.get("nodata_mask"))

    fragments = [f"size={width}x{height}", f"crs={crs}"]
    if clear_pct is not None:
        fragments.append(f"clear={clear_pct:.1f}%")
    if land_pct is not None:
        fragments.append(f"land={land_pct:.1f}%")
    if nodata_pct is not None:
        fragments.append(f"nodata={nodata_pct:.1f}%")
    if scene_inputs.get("dem_path"):
        fragments.append("dem=loaded")
    if scene_inputs.get("slope_penalty_applied", False):
        fragments.append("slope_penalty=active")

    logger.info("Scene loaded: %s", " | ".join(fragments))


def log_reconstruction_preflight(logger, dem_path=None, reconstruction_config=None):
    """
    Validate reconstruction dependencies and log actionable warnings early.
    """
    config = dict(reconstruction_config or {})
    logger.info(
        "Reconstruction config: tide_method=%s | interpolation=%s | dem_weight=%.2f | dem_path=%s",
        config.get("tide_method", "pyTMD"),
        config.get("interpolation_method", "cubic_spline"),
        float(config.get("dem_weight", 0.3)),
        dem_path or "<auto>",
    )

    requirement_status = check_reconstruction_requirements(dem_path=dem_path)
    if requirement_status["missing"]:
        logger.error(
            "Missing required reconstruction dependencies: %s",
            ", ".join(requirement_status["missing"]),
        )
    else:
        logger.info("Core reconstruction dependencies are available.")

    for warning_message in requirement_status["warnings"]:
        logger.warning("Reconstruction preflight: %s", warning_message)

    return requirement_status


def log_method_results_summary(logger, results):
    """
    Log a concise per-method result summary.
    """
    for method_name, result in results.items():
        shoreline_count = len(result.get("shorelines", []))
        line = f"Method {method_name}: shoreline_count={shoreline_count}"

        reconstruction = result.get("reconstruction") or {}
        if reconstruction:
            line += (
                f" | reconstruction_confidence={reconstruction.get('confidence', 0.0):.2f}"
                f" | high_uncertainty={reconstruction.get('high_uncertainty', False)}"
            )

        tidal_correction = (result.get("postprocess") or {}).get("tidal_datum_correction", {})
        if tidal_correction:
            line += (
                f" | datum_corrected={tidal_correction.get('applied', False)}"
                f" | tide={tidal_correction.get('tide_level_m', 0.0):.2f}m"
            )

        reference_tide_normalization = (result.get("postprocess") or {}).get("reference_tide_normalization", {})
        if reference_tide_normalization:
            line += (
                f" | ref_tide_normalized={reference_tide_normalization.get('applied', False)}"
                f" | ref_shift={reference_tide_normalization.get('mean_abs_shift_m', 0.0):.1f}m"
            )

        logger.info(line)
