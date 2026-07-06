import numpy as np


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
