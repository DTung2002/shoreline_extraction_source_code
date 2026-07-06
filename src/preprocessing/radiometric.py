import numpy as np


def to_reflectance(arr):
    """
    Scale Sentinel-2 DN values to reflectance (0-1 range).
    Assumes a scaling factor of 10000 if values are significantly larger than 1.
    """
    arr = np.asarray(arr, dtype=np.float32)
    # Check if data is likely in DN (Sentinel-2 L1C/L2A typical range is 0-10000)
    # If the max value is small, it might already be reflectance [0, 1]
    scale = 10000.0 if np.nanmax(arr) > 1.5 else 1.0
    return arr / scale


