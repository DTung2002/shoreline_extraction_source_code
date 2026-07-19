import numpy as np
from rasterio.enums import Resampling
from scipy.ndimage import distance_transform_edt
from skimage import morphology

from src.io.s2_reader import read_band
from src.preprocessing.radiometric import to_reflectance


SCL_BLOCKED_CLASSES = (0, 1, 3, 8, 9, 10, 11)


def build_scl_clear_mask(scl):
    """
    Convert Sentinel-2 SCL classes into a clear-pixel mask.
    """
    scl_classes = np.rint(np.asarray(scl)).astype(np.int16)
    return ~np.isin(scl_classes, SCL_BLOCKED_CLASSES)


def load_clear_mask(safe_path, reference_profile):
    """
    Load the SCL/QA mask if available and resample it to match the reference resolution.
    Returns a boolean mask where True means usable clear-surface pixels.
    """
    try:
        scl, _ = read_band(
            safe_path,
            "SCL",
            target_profile=reference_profile,
            resampling=Resampling.nearest,
        )
        return build_scl_clear_mask(scl)
    except FileNotFoundError:
        pass

    try:
        qa60, _ = read_band(
            safe_path,
            "QA60",
            target_profile=reference_profile,
            resampling=Resampling.nearest,
        )
    except FileNotFoundError:
        return None

    return qa60 == 0


def build_clear_mask(b02, b03, b04, nir, swir, qa_clear_mask=None):
    """
    Identify clear pixels using individual band reflectance conversion.
    """
    blue = to_reflectance(b02)
    green = to_reflectance(b03)
    red = to_reflectance(b04)
    nir_ref = to_reflectance(nir)
    swir_ref = to_reflectance(swir)

    visible = np.stack([blue, green, red], axis=0)
    vis_mean = visible.mean(axis=0)
    vis_spread = visible.max(axis=0) - visible.min(axis=0)

    # Bright cloud detection. Keep this stricter than a generic bright-object
    # test so white roofs, sand, and dry urban surfaces remain observable.
    bright_cloud = (
        (vis_mean > 0.32)
        & (blue > 0.28)
        & (nir_ref > 0.24)
        & (swir_ref > 0.18)
        & (vis_spread < 0.14)
        & (blue >= 0.85 * red)
        & (blue >= 0.75 * swir_ref)
    )
    
    thick_cloud = (
        (vis_mean > 0.45)
        & (blue > 0.34)
        & (nir_ref > 0.32)
        & (vis_spread < 0.18)
        & (blue >= 0.8 * red)
    )
    very_bright_cloud = (
        (vis_mean > 0.43)
        & (blue > 0.34)
        & (green > 0.34)
        & (red > 0.32)
        & (nir_ref > 0.28)
        & (vis_spread < 0.16)
        & (blue >= 0.78 * red)
        & (swir_ref < 0.45)
    )
    
    if qa_clear_mask is not None:
        high_confidence_cloud = morphology.binary_dilation(very_bright_cloud, morphology.disk(1))
        return np.asarray(qa_clear_mask, dtype=bool) & (~high_confidence_cloud)

    cloud_mask = morphology.binary_dilation(
        bright_cloud | thick_cloud | very_bright_cloud,
        morphology.disk(2),
    )
    clear_mask = ~cloud_mask
    return clear_mask

def inpaint_cloudy_prob(prob, clear_mask, nearest_clear_indices=None):
    """
    Fill cloudy / masked pixels in the probability map by copying the value
    of the nearest spatially-clear pixel (EDT nearest-neighbour inpainting).

    This prevents cloud regions from being hard-coded to 0 (False land),
    which would split the ocean mask and erase shoreline segments near clouds.

    Parameters
    ----------
    prob : np.ndarray, float32
        Water probability map with arbitrary values under cloudy pixels.
    clear_mask : np.ndarray, bool
        True where the pixel is cloud-free and the probability is reliable.

    Returns
    -------
    np.ndarray, float32
        Probability map with cloudy pixels filled by nearest clear-pixel value.
    """
    prob = np.asarray(prob, dtype=np.float32).copy()
    clear_mask = np.asarray(clear_mask, dtype=bool)

    if clear_mask.all():
        return prob  # nothing to fill

    nearest_idx = nearest_clear_indices
    if nearest_idx is None:
        # EDT: for each pixel, find coordinates of nearest True (clear) pixel
        _, nearest_idx = distance_transform_edt(~clear_mask, return_indices=True)
    # Copy nearest clear pixel's probability into every cloudy pixel
    filled = prob[tuple(nearest_idx)]  # shape matches prob
    prob = np.where(clear_mask, prob, filled)
    return prob


def build_land_mask(b03, b04, nir, swir, clear_mask):
    """
    Generate a robust land mask using original spectral heuristics.
    """
    green = to_reflectance(b03)
    red = to_reflectance(b04)
    nir_ref = to_reflectance(nir)
    swir_ref = to_reflectance(swir)

    # Compute indices
    ndvi = (nir_ref - red) / (nir_ref + red + 1e-6)
    ndwi = (green - nir_ref) / (green + nir_ref + 1e-6)
    green_swir_index = (green - swir_ref) / (green + swir_ref + 1e-6)

    # Combined land heuristics
    strong_land = (
        ((ndvi > 0.12) & (nir_ref > 0.16))
        | ((swir_ref > 0.18) & (green_swir_index < 0.02))
        | ((swir_ref > 0.15) & (ndwi < 0.0) & (green_swir_index < 0.05) & (red > 0.08))
    )
    
    land_mask = clear_mask & strong_land
    
    # Morphological cleaning
    land_mask = morphology.binary_opening(land_mask, morphology.disk(2))
    land_mask = morphology.binary_closing(land_mask, morphology.disk(3))
    land_mask = morphology.remove_small_objects(land_mask, min_size=256)
    
    return land_mask
