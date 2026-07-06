"""
Main reconstruction module that integrates all components.

This module provides the high-level API for shoreline reconstruction
in cloud-covered areas.
"""

import numpy as np
import warnings

from src.reconstruction.cloud_mask import (
    create_cloud_gap_mask,
    create_core_cloud_mask,
    detect_shoreline_gap_regions,
    identify_shoreline_gap,
    classify_gap_zone,
    _extract_observed_shoreline,
)
from src.reconstruction.geometry_engine import (
    generate_shoreline_candidate,
)
from src.reconstruction.dem_integration import (
    load_dem_data,
    compute_slope_from_dem,
    extract_dem_contour,
    validate_dem_contour,
    correct_dem_for_tide,
)
from src.reconstruction.tide import (
    validate_tide_data,
)
from src.reconstruction.spatial_inpainting import (
    fill_cloud_gaps_in_mask,
    inpaint_spectral,
)
from src.reconstruction.confidence import (
    compute_reconstruction_confidence,
    flag_high_uncertainty,
    generate_confidence_report,
)


class ShorelineReconstructor:
    """
    Main class for shoreline reconstruction in cloud-covered areas.
    
    This class integrates cloud mask processing, geometry interpolation,
    DEM/tide constraints, and confidence scoring to reconstruct shorelines
    interrupted by clouds.
    
    Parameters
    ----------
    dem_path : str, optional
        Path to DEM GeoTIFF file. If None, reconstruction will not use DEM.
    tide_method : str, optional
        Method for tide prediction: 'pyTMD', 'static', or 'harmonic'.
    dem_resolution : float, optional
        Resolution of DEM in meters. Default is 30m (SRTM).
    interpolation_method : str, optional
        Method for geometric interpolation: 'cubic_spline', 'polynomial', 'linear'.
    dem_weight : float, optional
        Weight for DEM constraint in fusion (0-1). Default is 0.3.
    """
    
    def __init__(
        self,
        dem_path=None,
        tide_method='pyTMD',
        dem_resolution=30,
        interpolation_method='cubic_spline',
        dem_weight=0.3,
        dem_data=None,
        dem_profile=None,
        slope_data=None,
    ):
        self.dem_path = dem_path
        self.tide_method = tide_method
        self.dem_resolution = dem_resolution
        self.interpolation_method = interpolation_method
        self.dem_weight = dem_weight
        
        # Loaded data (lazy loading)
        self._dem_data = None if dem_data is None else np.asarray(dem_data, dtype=np.float32)
        self._dem_profile = dem_profile
        self._slope_data = None if slope_data is None else np.asarray(slope_data, dtype=np.float32)
    
    def load_dem(self, target_profile=None):
        """Load DEM data if path is provided."""
        if self.dem_path is None:
            warnings.warn("No DEM path provided. DEM-based constraints will be disabled.")
            return False
        
        try:
            self._dem_data, self._dem_profile = load_dem_data(
                self.dem_path, target_profile
            )
            self._slope_data = compute_slope_from_dem(self._dem_data, self.dem_resolution)
            return True
        except Exception as e:
            warnings.warn(f"Failed to load DEM from {self.dem_path}: {e}. Continuing without DEM.")
            return False

    @staticmethod
    def _compute_roi_bounds(mask, shape, margin=48):
        coords = np.column_stack(np.where(mask))
        if len(coords) == 0:
            return None

        min_row = max(int(coords[:, 0].min()) - margin, 0)
        max_row = min(int(coords[:, 0].max()) + margin + 1, shape[0])
        min_col = max(int(coords[:, 1].min()) - margin, 0)
        max_col = min(int(coords[:, 1].max()) + margin + 1, shape[1])
        return min_row, max_row, min_col, max_col

    @staticmethod
    def _offset_shoreline(shoreline, row_offset, col_offset):
        shoreline = np.asarray(shoreline, dtype=float)
        if len(shoreline) == 0:
            return shoreline
        shoreline = shoreline.copy()
        shoreline[:, 0] += row_offset
        shoreline[:, 1] += col_offset
        return shoreline

    @staticmethod
    def _rowcol_to_xy(shoreline):
        shoreline = np.asarray(shoreline, dtype=float)
        if len(shoreline) == 0:
            return shoreline
        return shoreline[:, [1, 0]]

    @staticmethod
    def _rasterize_shoreline(shoreline, shape):
        from skimage import draw

        line_mask = np.zeros(shape, dtype=bool)
        shoreline = np.asarray(shoreline, dtype=float)
        if len(shoreline) == 0:
            return line_mask

        shoreline_px = np.rint(shoreline).astype(int)
        shoreline_px[:, 0] = np.clip(shoreline_px[:, 0], 0, shape[0] - 1)
        shoreline_px[:, 1] = np.clip(shoreline_px[:, 1], 0, shape[1] - 1)

        if len(shoreline_px) == 1:
            line_mask[shoreline_px[0, 0], shoreline_px[0, 1]] = True
            return line_mask

        for start, end in zip(shoreline_px[:-1], shoreline_px[1:]):
            rr, cc = draw.line(start[0], start[1], end[0], end[1])
            line_mask[rr, cc] = True
        return line_mask

    @staticmethod
    def _build_gap_context_mask(water_mask, cloud_gap_mask, gap_region, search_radius=12, dilation_radius=5):
        from skimage import morphology

        gap_region = np.asarray(gap_region, dtype=bool)
        if not np.any(gap_region):
            return gap_region

        observed_shoreline = _extract_observed_shoreline(water_mask, cloud_gap_mask)
        if not np.any(observed_shoreline):
            return np.zeros_like(gap_region, dtype=bool)

        gap_boundary = morphology.dilation(gap_region, morphology.disk(1)) & ~gap_region
        search_zone = morphology.dilation(gap_boundary, morphology.disk(search_radius))
        support = observed_shoreline & search_zone
        if not np.any(support):
            return np.zeros_like(gap_region, dtype=bool)

        context = morphology.dilation(support, morphology.disk(dilation_radius)) & gap_region
        return context

    @classmethod
    def _build_shoreline_apply_mask(
        cls,
        gap_region,
        shoreline,
        support_mask=None,
        line_buffer_radius=4,
        support_buffer_radius=2,
    ):
        from skimage import morphology

        gap_region = np.asarray(gap_region, dtype=bool)
        apply_mask = np.zeros_like(gap_region, dtype=bool)

        if len(shoreline) > 0:
            line_mask = cls._rasterize_shoreline(shoreline, gap_region.shape)
            apply_mask |= morphology.dilation(line_mask, morphology.disk(line_buffer_radius))

        if support_mask is not None and np.any(support_mask):
            apply_mask |= morphology.dilation(
                np.asarray(support_mask, dtype=bool),
                morphology.disk(support_buffer_radius),
            )

        apply_mask &= gap_region
        return apply_mask
    
    def reconstruct(self, water_mask, clear_mask, timestamp, location,
                   image_data=None, profile=None, metadata=None):
        """
        Reconstruct shoreline in cloud-covered areas.
        
        Parameters
        ----------
        water_mask : np.ndarray, bool
            Binary water mask from water detection.
        clear_mask : np.ndarray, bool
            Boolean mask where True indicates clear pixels.
        timestamp : datetime or str
            Timestamp of image acquisition.
        location : tuple
            (latitude, longitude) of scene center.
        image_data : np.ndarray, optional
            Multi-spectral image for inpainting (for visualization only).
        profile : dict, optional
            Rasterio profile for georeferencing.
        metadata : dict, optional
            Additional metadata (scene ID, etc.).
        
        Returns
        -------
        dict
            Dictionary containing:
            - 'reconstructed_water_mask': Water mask with gaps filled
            - 'reconstructed_shorelines': List of reconstructed shoreline segments
            - 'confidence': Confidence information
            - 'inpainted_image': Inpainted image (if image_data provided)
            - 'report': Human-readable report
        """
        water_mask = np.asarray(water_mask, dtype=bool)
        clear_mask = np.asarray(clear_mask, dtype=bool)

        if self._dem_data is None and self.dem_path is not None:
            self.load_dem(profile)

        cloud_gap_mask = create_cloud_gap_mask(clear_mask, dilation_radius=5)
        core_cloud_mask = create_core_cloud_mask(clear_mask)
        gap_info = detect_shoreline_gap_regions(
            water_mask,
            clear_mask,
            dilation_radius=5,
            min_gap_width=3,
            transition_radius=50,
        )

        if not np.any(gap_info['gap_mask']):
            return {
                'reconstructed_water_mask': water_mask.copy(),
                'reconstructed_shorelines': [],
                'reconstruction_zone_mask': np.zeros_like(water_mask, dtype=bool),
                'confidence': {
                    'confidence': 1.0,
                    'components': {'gap': 1.0, 'geometry': 1.0, 'dem': 1.0, 'tide': 1.0, 'slope': 1.0},
                    'flags': [],
                    'weights_used': {},
                    'high_uncertainty': False,
                    'reasons': [],
                },
                'inpainted_image': inpaint_spectral(image_data, core_cloud_mask) if image_data is not None else None,
                'report': "No cloud gaps detected along shoreline.",
                'gap_info': gap_info,
                'reconstruction_applied': False,
            }

        tide_result = validate_tide_data(timestamp, location, method=self.tide_method)
        tide_level = tide_result['tide_level']
        all_reconstructed_shorelines = []
        gap_confidence_results = []

        reconstructed_mask = water_mask.copy()
        reconstruction_zone_mask = np.zeros_like(water_mask, dtype=bool)

        for i, gap_region in enumerate(gap_info['gap_regions']):
            roi_bounds = self._compute_roi_bounds(gap_region, water_mask.shape)
            if roi_bounds is None:
                continue

            min_row, max_row, min_col, max_col = roi_bounds
            roi_slice = np.s_[min_row:max_row, min_col:max_col]
            local_gap_region = np.asarray(gap_region[roi_slice], dtype=bool)
            local_water_mask = np.asarray(reconstructed_mask[roi_slice], dtype=bool)
            local_cloud_gap_mask = np.asarray(cloud_gap_mask[roi_slice], dtype=bool)
            local_dem = None
            local_slope = None
            local_dem_contour = None
            local_dem_contour_valid = False

            if self._dem_data is not None:
                local_dem = np.asarray(self._dem_data[roi_slice], dtype=np.float32)
                corrected_local_dem = correct_dem_for_tide(local_dem, tide_level)
                local_dem_contour = extract_dem_contour(corrected_local_dem, 0.0)
                local_dem_contour_valid = len(local_dem_contour) > 0
                if self._slope_data is not None:
                    local_slope = np.asarray(self._slope_data[roi_slice], dtype=np.float32)

            zone_type = classify_gap_zone(
                local_water_mask,
                local_gap_region,
                local_dem,
            )
            local_context_mask = self._build_gap_context_mask(
                local_water_mask,
                local_cloud_gap_mask,
                local_gap_region,
            )

            if zone_type in ['deep_land', 'deep_water']:
                if np.any(local_context_mask):
                    gap_filled = fill_cloud_gaps_in_mask(
                        local_water_mask, local_context_mask, method='majority_vote'
                    )
                    local_updated = local_water_mask.copy()
                    local_updated[local_context_mask] = gap_filled[local_context_mask]
                    reconstructed_mask[roi_slice] = local_updated
                    reconstruction_zone_mask[roi_slice] |= local_context_mask
                gap_confidence_results.append({
                    'confidence': 0.8,
                    'components': {'gap': 0.8, 'geometry': 0.8, 'dem': 0.5, 'tide': 0.5, 'slope': 0.5},
                    'flags': [],
                    'weights_used': {'gap': 0.25, 'geometry': 0.30, 'dem': 0.20, 'tide': 0.15, 'slope': 0.10},
                    'high_uncertainty': False,
                })
                continue

            geometry_result = generate_shoreline_candidate(
                local_water_mask,
                local_cloud_gap_mask,
                local_gap_region,
                dem_contour=local_dem_contour if local_dem_contour_valid else None,
                dem_weight=self.dem_weight,
                method=self.interpolation_method
            )

            if len(geometry_result['shoreline']) == 0:
                if np.any(local_context_mask):
                    gap_filled = fill_cloud_gaps_in_mask(
                        local_water_mask, local_context_mask, method='majority_vote'
                    )
                    local_updated = local_water_mask.copy()
                    local_updated[local_context_mask] = gap_filled[local_context_mask]
                    reconstructed_mask[roi_slice] = local_updated
                    reconstruction_zone_mask[roi_slice] |= local_context_mask
                gap_confidence_results.append({
                    'confidence': 0.2,
                    'components': {'gap': 0.2, 'geometry': 0.0, 'dem': 0.5, 'tide': 0.5, 'slope': 0.5},
                    'flags': [geometry_result.get('warning', 'Failed to reconstruct shoreline gap')],
                    'weights_used': {'gap': 0.25, 'geometry': 0.30, 'dem': 0.20, 'tide': 0.15, 'slope': 0.10},
                    'high_uncertainty': True,
                })
                continue

            dem_validation = None
            if local_dem_contour_valid:
                dem_validation = validate_dem_contour(
                    local_dem_contour, geometry_result['shoreline']
                )

            confidence_result = compute_reconstruction_confidence(
                gap_info={'gap_sizes': gap_info['gap_sizes'][i:i+1]},
                geometry_result=geometry_result,
                dem_validation=dem_validation,
                tide_info=tide_result,
                slope_data=local_slope
            )

            gap_confidence_results.append(confidence_result)
            local_apply_mask = self._build_shoreline_apply_mask(
                local_gap_region,
                geometry_result['shoreline'],
                support_mask=local_context_mask,
            )
            if np.any(local_apply_mask):
                local_reconstructed = self._fill_gap_with_shoreline(
                    local_water_mask, local_apply_mask, geometry_result['shoreline']
                )
                reconstructed_mask[roi_slice] = local_reconstructed
                reconstruction_zone_mask[roi_slice] |= local_apply_mask
                all_reconstructed_shorelines.append(
                    self._rowcol_to_xy(
                        self._offset_shoreline(geometry_result['shoreline'], min_row, min_col)
                    )
                )

        inpainted_image = None
        if image_data is not None:
            inpainted_image = inpaint_spectral(image_data, core_cloud_mask)

        overall_confidence = float(
            np.mean([item['confidence'] for item in gap_confidence_results])
        ) if gap_confidence_results else 1.0

        aggregated_components = {}
        for key in ('gap', 'geometry', 'dem', 'tide', 'slope'):
            values = [
                item.get('components', {}).get(key)
                for item in gap_confidence_results
                if key in item.get('components', {})
            ]
            if values:
                aggregated_components[key] = float(np.mean(values))

        aggregated_flags = []
        aggregated_severe_flags = []
        aggregated_info_flags = []
        for item in gap_confidence_results:
            aggregated_flags.extend(item.get('flags', []))
            aggregated_severe_flags.extend(item.get('severe_flags', []))
            aggregated_info_flags.extend(item.get('info_flags', []))
        aggregated_flags = list(dict.fromkeys(aggregated_flags))
        aggregated_severe_flags = list(dict.fromkeys(aggregated_severe_flags))
        aggregated_info_flags = list(dict.fromkeys(aggregated_info_flags))

        confidence_result = {
            'confidence': overall_confidence,
            'components': aggregated_components,
            'flags': aggregated_flags,
            'severe_flags': aggregated_severe_flags,
            'info_flags': aggregated_info_flags,
            'weights_used': (
                gap_confidence_results[0].get('weights_used', {})
                if gap_confidence_results else {}
            ),
        }

        uncertainty_info = flag_high_uncertainty(confidence_result)
        confidence_result['high_uncertainty'] = uncertainty_info['high_uncertainty']
        confidence_result['reasons'] = uncertainty_info['reasons']

        report = generate_confidence_report(
            confidence_result, gap_info, metadata
        )

        return {
            'reconstructed_water_mask': reconstructed_mask,
            'reconstructed_shorelines': all_reconstructed_shorelines,
            'reconstruction_zone_mask': reconstruction_zone_mask,
            'confidence': confidence_result,
            'inpainted_image': inpainted_image,
            'report': report,
            'gap_info': gap_info,
            'reconstruction_applied': bool(np.any(reconstruction_zone_mask)),
        }
    
    def _fill_gap_with_shoreline(self, water_mask, gap_region, shoreline):
        """
        Fill a gap region using the reconstructed shoreline.
        
        The shoreline divides the gap into water and land parts.
        """
        if len(shoreline) == 0:
            return water_mask

        result = water_mask.copy()
        gap_region = np.asarray(gap_region, dtype=bool)
        shoreline = np.asarray(shoreline, dtype=float)

        from scipy.ndimage import distance_transform_edt
        from skimage import draw, measure, morphology

        line_mask = np.zeros_like(gap_region, dtype=bool)
        shoreline_px = np.rint(shoreline).astype(int)
        shoreline_px[:, 0] = np.clip(shoreline_px[:, 0], 0, gap_region.shape[0] - 1)
        shoreline_px[:, 1] = np.clip(shoreline_px[:, 1], 0, gap_region.shape[1] - 1)
        for start, end in zip(shoreline_px[:-1], shoreline_px[1:]):
            rr, cc = draw.line(start[0], start[1], end[0], end[1])
            line_mask[rr, cc] = True

        barrier = morphology.dilation(line_mask, morphology.disk(1)) & gap_region
        split_region = gap_region & ~barrier
        labels = measure.label(split_region, connectivity=2)

        if labels.max() < 2:
            filled = fill_cloud_gaps_in_mask(result, gap_region, method='majority_vote')
            result[gap_region] = filled[gap_region]
            return result

        assignments = np.full(gap_region.shape, -1, dtype=np.int8)
        for label_id in range(1, labels.max() + 1):
            component = labels == label_id
            context = morphology.dilation(component, morphology.disk(2)) & ~gap_region
            if not np.any(context):
                continue

            water_ratio = float(np.mean(result[context]))
            assignments[component] = 1 if water_ratio >= 0.5 else 0

        assigned_mask = assignments >= 0
        if not np.any(assigned_mask):
            filled = fill_cloud_gaps_in_mask(result, gap_region, method='majority_vote')
            result[gap_region] = filled[gap_region]
            return result

        remaining = gap_region & ~assigned_mask
        if np.any(remaining):
            _, nearest = distance_transform_edt(~assigned_mask, return_indices=True)
            nearest_rows = nearest[0][remaining]
            nearest_cols = nearest[1][remaining]
            assignments[remaining] = assignments[nearest_rows, nearest_cols]

        result[gap_region] = assignments[gap_region] > 0
        return result
def reconstruct_shoreline(water_mask, clear_mask, timestamp, location,
                         dem_path=None, tide_method='pyTMD',
                         interpolation_method='cubic_spline',
                         dem_weight=0.3, dem_data=None,
                         dem_profile=None, slope_data=None, **kwargs):
    """
    Convenience function for shoreline reconstruction.
    
    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask.
    clear_mask : np.ndarray, bool
        Clear mask where True indicates clear pixels.
    timestamp : datetime or str
        Timestamp of image acquisition.
    location : tuple
        (latitude, longitude) of scene center.
    dem_path : str, optional
        Path to DEM file.
    tide_method : str, optional
        Tide prediction method.
    interpolation_method : str, optional
        Geometric interpolation method.
    dem_weight : float, optional
        Weight for DEM constraint.
    **kwargs
        Additional arguments passed to ShorelineReconstructor.reconstruct().
    
    Returns
    -------
    dict
        Reconstruction result.
    """
    reconstructor = ShorelineReconstructor(
        dem_path=dem_path,
        tide_method=tide_method,
        interpolation_method=interpolation_method,
        dem_weight=dem_weight,
        dem_data=dem_data,
        dem_profile=dem_profile,
        slope_data=slope_data,
    )
    
    return reconstructor.reconstruct(
        water_mask, clear_mask, timestamp, location, **kwargs
    )
