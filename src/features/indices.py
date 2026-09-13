import numpy as np


def _to_reflectance(arr):
    arr = np.asarray(arr, dtype=np.float32)
    finite = arr[np.isfinite(arr)]
    scale = 10000.0 if finite.size and np.nanmax(finite) > 1.5 else 1.0
    return arr / scale


def compute_ndwi(green, nir, mask=None):
    green = np.asarray(green, dtype=np.float32)
    nir = np.asarray(nir, dtype=np.float32)
    ndwi = (green - nir) / (green + nir + 1e-6)
    if mask is None:
        return ndwi

    ndwi = ndwi.copy()
    ndwi[~mask] = -1.0
    return ndwi


def compute_mndwi(green, swir, mask=None):
    green = np.asarray(green, dtype=np.float32)
    swir = np.asarray(swir, dtype=np.float32)
    mndwi = (green - swir) / (green + swir + 1e-6)
    if mask is None:
        return mndwi

    mndwi = mndwi.copy()
    mndwi[~mask] = -1.0
    return mndwi


def compute_awei_sh(blue, green, nir, swir1, swir2, mask=None):
    """Compute the shadow-resistant Automated Water Extraction Index.

    AWEI_sh follows Feyisa et al. (2014):
    ``Blue + 2.5 Green - 1.5 (NIR + SWIR1) - 0.25 SWIR2``.
    Inputs may be Sentinel-2 digital numbers or reflectance values.
    """
    blue = _to_reflectance(blue)
    green = _to_reflectance(green)
    nir = _to_reflectance(nir)
    swir1 = _to_reflectance(swir1)
    swir2 = _to_reflectance(swir2)
    awei = blue + 2.5 * green - 1.5 * (nir + swir1) - 0.25 * swir2
    awei = np.asarray(awei, dtype=np.float32)
    if mask is None:
        return awei

    awei = awei.copy()
    awei[~np.asarray(mask, dtype=bool)] = -1.0
    return awei


def compute_awei_nsh(green, nir, swir1, swir2, mask=None):
    """Compute the no-shadow Automated Water Extraction Index."""
    green = _to_reflectance(green)
    nir = _to_reflectance(nir)
    swir1 = _to_reflectance(swir1)
    swir2 = _to_reflectance(swir2)
    awei = 4.0 * (green - swir1) - (0.25 * nir + 2.75 * swir2)
    awei = np.asarray(awei, dtype=np.float32)
    if mask is None:
        return awei

    awei = awei.copy()
    awei[~np.asarray(mask, dtype=bool)] = -1.0
    return awei
