"""
Reconstruction module for cloud-occluded shoreline recovery.

This module provides single-temporal estimation of shorelines in cloud-covered
regions using geometric interpolation and DEM/tide constraints.

Quick Start
-----------
>>> from src.reconstruction import reconstruct_shoreline
>>> result = reconstruct_shoreline(
...     water_mask=water_mask,
...     clear_mask=clear_mask,
...     timestamp=timestamp,
...     location=(lat, lon),
...     dem_path="path/to/dem.tif"
... )
>>> reconstructed_mask = result['reconstructed_water_mask']
>>> confidence = result['confidence']['confidence']

Configuration Presets
---------------------
>>> from src.reconstruction import get_preset_config
>>> config = get_preset_config('balanced')  # Options: 'fast', 'balanced', 'precise', 'dem_only'
"""

from src.reconstruction.cloud_mask import (
    create_cloud_gap_mask,
    create_core_cloud_mask,
    create_expanded_cloud_mask,
    identify_shoreline_gap,
    classify_gap_zone,
)
from src.reconstruction.geometry_engine import (
    extract_shoreline_endpoints,
    compute_tangent_vectors,
    interpolate_shoreline,
    generate_shoreline_candidate,
)
from src.reconstruction.dem_integration import (
    load_dem_data,
    extract_dem_contour,
    fuse_geometry_with_dem,
    compute_slope_from_dem,
    validate_dem_contour,
    correct_dem_for_tide,
)
from src.reconstruction.tide import (
    get_tide_level,
    validate_tide_data,
    get_water_level_for_shoreline,
)
from src.reconstruction.spatial_inpainting import (
    inpaint_spectral,
    inpaint_water_probability,
    fill_cloud_gaps_in_mask,
)
from src.reconstruction.confidence import (
    compute_reconstruction_confidence,
    create_confidence_map,
    flag_high_uncertainty,
    generate_confidence_report,
)
from src.reconstruction.reconstructor import (
    ShorelineReconstructor,
    reconstruct_shoreline,
)
from src.reconstruction.workflow import (
    apply_cloud_reconstruction,
    reconstruct_and_extract_shoreline,
    create_reconstruction_workflow,
    get_preset_config,
    RECONSTRUCTION_PRESETS,
    check_reconstruction_requirements,
)

__all__ = [
    # Cloud mask
    "create_cloud_gap_mask",
    "create_core_cloud_mask",
    "create_expanded_cloud_mask",
    "identify_shoreline_gap",
    "classify_gap_zone",
    # Geometry engine
    "extract_shoreline_endpoints",
    "compute_tangent_vectors",
    "interpolate_shoreline",
    "generate_shoreline_candidate",
    # DEM integration
    "load_dem_data",
    "extract_dem_contour",
    "fuse_geometry_with_dem",
    "compute_slope_from_dem",
    "validate_dem_contour",
    "correct_dem_for_tide",
    # Tide
    "get_tide_level",
    "validate_tide_data",
    "get_water_level_for_shoreline",
    # Spatial inpainting
    "inpaint_spectral",
    "inpaint_water_probability",
    "fill_cloud_gaps_in_mask",
    # Confidence
    "compute_reconstruction_confidence",
    "create_confidence_map",
    "flag_high_uncertainty",
    "generate_confidence_report",
    # Main reconstructor
    "ShorelineReconstructor",
    "reconstruct_shoreline",
    # Workflow integration
    "apply_cloud_reconstruction",
    "reconstruct_and_extract_shoreline",
    "create_reconstruction_workflow",
    "get_preset_config",
    "RECONSTRUCTION_PRESETS",
    "check_reconstruction_requirements",
]
