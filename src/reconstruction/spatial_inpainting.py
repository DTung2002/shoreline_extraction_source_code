"""
Spatial inpainting for cloud-covered regions.

This module handles spectral inpainting of cloud-covered areas
for visualization purposes only. The inpainted values should NOT
be used for shoreline extraction - that is handled by the geometry
engine and DEM integration modules.
"""

import numpy as np
from scipy import ndimage
from skimage import morphology
import warnings


def inpaint_spectral(image, cloud_mask, method='telea', radius=5):
    """
    Inpaint spectral values in cloud-covered regions.
    
    This is for VISUALIZATION ONLY. Do not use inpainted values
    for water detection or shoreline extraction.
    
    Parameters
    ----------
    image : np.ndarray
        Multi-spectral image (H, W, C) or single band (H, W).
    cloud_mask : np.ndarray, bool
        Boolean mask where True indicates cloud pixels.
    method : str, optional
        Inpainting method: 'telea', 'ns' (Navier-Stokes), or 'nearest'.
    radius : int, optional
        Search radius for inpainting in pixels.
    
    Returns
    -------
    np.ndarray
        Inpainted image with same shape as input.
    """
    image = np.asarray(image, dtype=np.float32)
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    
    if not np.any(cloud_mask):
        return image.copy()
    
    if method == 'telea':
        try:
            return _inpaint_telea(image, cloud_mask, radius)
        except Exception as e:
            warnings.warn(f"Telea inpainting failed: {e}. Falling back to nearest.")
            return _inpaint_nearest(image, cloud_mask)
    
    elif method == 'ns':
        try:
            return _inpaint_navier_stokes(image, cloud_mask, radius)
        except Exception as e:
            warnings.warn(f"Navier-Stokes inpainting failed: {e}. Falling back to nearest.")
            return _inpaint_nearest(image, cloud_mask)
    
    elif method == 'nearest':
        return _inpaint_nearest(image, cloud_mask)
    
    else:
        warnings.warn(f"Unknown inpainting method: {method}. Using nearest.")
        return _inpaint_nearest(image, cloud_mask)


def _inpaint_telea(image, cloud_mask, radius):
    """
    Telea inpainting method (fast marching method).
    
    Uses OpenCV's inpaint function if available, otherwise falls back
    to a simplified implementation.
    """
    try:
        import cv2
        
        # OpenCV expects uint8 for inpainting
        # Scale to 0-255, inpaint, then scale back
        needs_scaling = False
        if image.dtype != np.uint8:
            needs_scaling = True
            img_uint8 = _scale_to_uint8(image)
        else:
            img_uint8 = image
        
        # Convert mask to uint8 (0 = source, 255 = to inpaint)
        mask_uint8 = (cloud_mask * 255).astype(np.uint8)
        
        # Apply inpainting for each channel
        if image.ndim == 2:
            # Single band
            result_uint8 = cv2.inpaint(img_uint8, mask_uint8, radius, cv2.INPAINT_TELEA)
        else:
            # Multi-band
            channels = cv2.split(img_uint8)
            inpainted_channels = []
            for ch in channels:
                inpainted = cv2.inpaint(ch, mask_uint8, radius, cv2.INPAINT_TELEA)
                inpainted_channels.append(inpainted)
            result_uint8 = cv2.merge(inpainted_channels)
        
        if needs_scaling:
            # Scale back to original range
            result = _scale_from_uint8(result_uint8, image)
        else:
            result = result_uint8
        
        return result
    
    except ImportError:
        warnings.warn("OpenCV not available. Falling back to nearest-neighbor inpainting.")
        return _inpaint_nearest(image, cloud_mask)


def _inpaint_navier_stokes(image, cloud_mask, radius):
    """
    Navier-Stokes inpainting method.
    
    Uses OpenCV's inpaint function with NS method if available.
    """
    try:
        import cv2
        
        # Similar to Telea but with NS method
        needs_scaling = False
        if image.dtype != np.uint8:
            needs_scaling = True
            img_uint8 = _scale_to_uint8(image)
        else:
            img_uint8 = image
        
        mask_uint8 = (cloud_mask * 255).astype(np.uint8)
        
        if image.ndim == 2:
            result_uint8 = cv2.inpaint(img_uint8, mask_uint8, radius, cv2.INPAINT_NS)
        else:
            channels = cv2.split(img_uint8)
            inpainted_channels = []
            for ch in channels:
                inpainted = cv2.inpaint(ch, mask_uint8, radius, cv2.INPAINT_NS)
                inpainted_channels.append(inpainted)
            result_uint8 = cv2.merge(inpainted_channels)
        
        if needs_scaling:
            result = _scale_from_uint8(result_uint8, image)
        else:
            result = result_uint8
        
        return result
    
    except ImportError:
        warnings.warn("OpenCV not available. Falling back to nearest-neighbor inpainting.")
        return _inpaint_nearest(image, cloud_mask)


def _inpaint_nearest(image, cloud_mask):
    """
    Nearest-neighbor inpainting using Euclidean distance transform.
    
    This is the simplest method - each cloud pixel gets the value
    of the nearest non-cloud pixel.
    """
    from scipy.ndimage import distance_transform_edt
    
    result = image.copy()
    
    if image.ndim == 2:
        # Single band
        _, indices = distance_transform_edt(cloud_mask, return_indices=True)
        result[cloud_mask] = image[indices[0][cloud_mask], indices[1][cloud_mask]]
    else:
        # Multi-band - inpaint each channel
        for c in range(image.shape[2]):
            _, indices = distance_transform_edt(cloud_mask, return_indices=True)
            result[cloud_mask, c] = image[indices[0][cloud_mask], indices[1][cloud_mask], c]
    
    return result


def _scale_to_uint8(image):
    """Scale image to uint8 range (0-255)."""
    min_val = np.nanmin(image)
    max_val = np.nanmax(image)
    
    if max_val - min_val < 1e-6:
        return np.zeros_like(image, dtype=np.uint8)
    
    scaled = (image - min_val) / (max_val - min_val) * 255
    return scaled.astype(np.uint8)


def _scale_from_uint8(uint8_image, reference):
    """Scale uint8 image back to reference range."""
    min_val = np.nanmin(reference)
    max_val = np.nanmax(reference)
    
    scaled = uint8_image.astype(np.float32) / 255.0 * (max_val - min_val) + min_val
    return scaled


def create_inpainting_mask(cloud_mask, dilation_radius=3):
    """
    Create an expanded mask for inpainting that includes cloud edges.
    
    Parameters
    ----------
    cloud_mask : np.ndarray, bool
        Original cloud mask.
    dilation_radius : int, optional
        Radius for dilation to catch cloud edges.
    
    Returns
    -------
    np.ndarray, bool
        Expanded mask for inpainting.
    """
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    
    if dilation_radius > 0:
        structure = morphology.disk(dilation_radius)
        expanded = morphology.dilation(cloud_mask, footprint=structure)
    else:
        expanded = cloud_mask.copy()
    
    return expanded


def inpaint_water_score(
    water_score_map,
    cloud_mask,
    water_mask,
    clear_shoreline_dist=10,
    honor_reconstructed_mask=False,
):
    """
    Specialized inpainting for water water_score maps.
    
    This method uses spatial context from the water mask and
    shoreline position to create a more realistic water_score
    field in cloud-covered areas.
    
    Parameters
    ----------
    water_score_map : np.ndarray
        Water water_score map (0-1).
    cloud_mask : np.ndarray, bool
        Cloud mask where True indicates cloud pixels.
    water_mask : np.ndarray, bool
        Binary water mask from clear areas. When ``honor_reconstructed_mask``
        is True, this is treated as a reconstructed water/land label map whose
        labels inside ``cloud_mask`` should be used to shape the water_score
        field.
    clear_shoreline_dist : int, optional
        Distance from clear shoreline to use for water_score estimation.
    honor_reconstructed_mask : bool, optional
        Use the supplied water/land labels inside cloud pixels instead of only
        looking at clear-neighbor context. This is intended for the cloud
        reconstruction workflow after geometry/DEM filling has updated the
        water mask.
    
    Returns
    -------
    np.ndarray
        Inpainted water_score map.
    """
    water_score_map = np.asarray(water_score_map, dtype=np.float32)
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    water_mask = np.asarray(water_mask, dtype=bool)
    
    if not np.any(cloud_mask):
        return water_score_map.copy()
    
    result = water_score_map.copy()

    # Strategy:
    # 1. Near water support -> high water_score
    # 2. Near land support -> low water_score
    # 3. Far from both -> use the same distance ratio formulation
    #
    # For normal inpainting the support is limited to clear pixels. After
    # reconstruction, the cloud-zone labels are no longer unknown: the geometry
    # engine has split them into water/land. Trust those labels so the extracted
    # water_score contour follows the reconstructed shoreline through clouds.
    if honor_reconstructed_mask:
        water_support = water_mask
        land_support = ~water_mask
    else:
        water_support = water_mask & ~cloud_mask
        land_support = ~water_mask & ~cloud_mask

    from scipy.ndimage import distance_transform_edt

    dist_to_water = distance_transform_edt(~water_support)
    dist_to_land = distance_transform_edt(~land_support)

    total_distance = dist_to_water + dist_to_land
    valid = cloud_mask & (total_distance > 0)
    if np.any(valid):
        estimated_score = np.clip(dist_to_land / np.maximum(total_distance, 1e-6), 0.1, 0.9)
        result[valid] = estimated_score[valid]

    return result


def fill_cloud_gaps_in_mask(binary_mask, cloud_mask, method='majority_vote', 
                           search_radius=15):
    """
    Fill gaps in binary mask caused by clouds.
    
    This uses the surrounding clear pixels to determine the most
    likely value for cloud-covered areas.
    
    Parameters
    ----------
    binary_mask : np.ndarray, bool
        Binary mask (e.g., water mask) with gaps from clouds.
    cloud_mask : np.ndarray, bool
        Cloud mask indicating where gaps are.
    method : str, optional
        Filling method: 'majority_vote', 'nearest', or 'interpolate'.
    search_radius : int, optional
        Radius for searching neighboring pixels.
    
    Returns
    -------
    np.ndarray, bool
        Filled binary mask.
    """
    binary_mask = np.asarray(binary_mask, dtype=bool)
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    
    if not np.any(cloud_mask):
        return binary_mask.copy()
    
    result = binary_mask.copy()
    
    if method == 'majority_vote':
        # Compute neighborhood water ratio over clear pixels in one pass.
        footprint = morphology.disk(search_radius).astype(np.float32)
        clear_pixels = (~cloud_mask).astype(np.float32)
        clear_water = (binary_mask & ~cloud_mask).astype(np.float32)

        clear_count = ndimage.convolve(clear_pixels, footprint, mode='constant', cval=0.0)
        water_count = ndimage.convolve(clear_water, footprint, mode='constant', cval=0.0)

        valid_neighbors = cloud_mask & (clear_count > 0)
        if np.any(valid_neighbors):
            result[valid_neighbors] = (
                water_count[valid_neighbors] / clear_count[valid_neighbors]
            ) >= 0.5
        # Where no clear neighbors exist, keep the original value.
    
    elif method == 'nearest':
        # Use nearest clear pixel
        from scipy.ndimage import distance_transform_edt
        _, indices = distance_transform_edt(cloud_mask, return_indices=True)
        result[cloud_mask] = binary_mask[indices[0][cloud_mask], indices[1][cloud_mask]]
    
    elif method == 'interpolate':
        # Smooth interpolation from clear pixels
        from scipy.interpolate import griddata
        
        clear_pixels = np.column_stack(np.where(~cloud_mask))
        clear_values = binary_mask[~cloud_mask].astype(float)
        
        cloud_pixels = np.column_stack(np.where(cloud_mask))
        
        if len(clear_pixels) > 3:
            interpolated = griddata(
                clear_pixels, clear_values, cloud_pixels,
                method='nearest'
            )
            result[cloud_mask] = interpolated > 0.5
    
    return result


def validate_inpainting(original_image, inpainted_image, cloud_mask, 
                       clear_mask, threshold=0.1):
    """
    Validate inpainting quality by checking edge continuity.
    
    Parameters
    ----------
    original_image : np.ndarray
        Original image (used for clear areas).
    inpainted_image : np.ndarray
        Inpainted image.
    cloud_mask : np.ndarray, bool
        Cloud mask.
    clear_mask : np.ndarray, bool
        Clear mask (inverse of cloud mask).
    threshold : float, optional
        Threshold for edge detection.
    
    Returns
    -------
    dict
        Dictionary containing quality metrics.
    """
    # Check edge continuity at cloud boundaries
    cloud_edge = morphology.dilation(cloud_mask) & clear_mask
    
    if not np.any(cloud_edge):
        return {
            'edge_continuity': 1.0,
            'mean_difference': 0.0,
            'valid': True
        }
    
    # Compare values at cloud edge
    orig_edge = original_image[cloud_edge]
    inpt_edge = inpainted_image[cloud_edge]
    
    mean_diff = np.mean(np.abs(orig_edge - inpt_edge))
    
    # Edge continuity: correlation between original and inpainted at edges
    if np.std(orig_edge) > 0 and np.std(inpt_edge) > 0:
        continuity = np.corrcoef(orig_edge.flatten(), inpt_edge.flatten())[0, 1]
        continuity = max(0, continuity)  # Ensure non-negative
    else:
        continuity = 1.0 if mean_diff < threshold else 0.0
    
    valid = continuity > 0.5 and mean_diff < threshold
    
    return {
        'edge_continuity': float(continuity),
        'mean_difference': float(mean_diff),
        'valid': bool(valid)
    }
