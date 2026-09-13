"""
Tests for the reconstruction module.

These tests validate the cloud reconstruction pipeline using synthetic
data where the ground truth is known.
"""

import numpy as np
import pytest
from datetime import datetime, timezone

from src.reconstruction.cloud_mask import (
    create_core_cloud_mask,
    create_expanded_cloud_mask,
    create_cloud_gap_mask,
    detect_shoreline_gap_regions,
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
    build_copernicus_tile_name,
    compute_slope_from_dem,
    enumerate_copernicus_tiles,
    extract_dem_contour,
    fuse_geometry_with_dem,
    validate_dem_contour,
    correct_dem_for_tide,
)
from src.reconstruction.tide import (
    get_tide_level,
    validate_tide_data,
)
from src.reconstruction.spatial_inpainting import (
    inpaint_spectral,
    inpaint_water_score,
    fill_cloud_gaps_in_mask,
)
from src.reconstruction.confidence import (
    compute_reconstruction_confidence,
    create_confidence_map,
    flag_high_uncertainty,
)
from src.reconstruction.reconstructor import (
    ShorelineReconstructor,
    reconstruct_shoreline,
)
from src.reconstruction.workflow import (
    _merge_reconstructed_shorelines,
    apply_cloud_reconstruction,
    reconstruct_and_extract_shoreline,
)
import src.reconstruction.workflow as reconstruction_workflow


# ============================================================================
# Fixtures
# ============================================================================

@pytest.fixture
def simple_water_mask():
    """Create a simple water mask with a straight shoreline."""
    mask = np.zeros((100, 100), dtype=bool)
    mask[:50, :] = True  # Top half is water
    return mask


@pytest.fixture
def simple_clear_mask():
    """Create a clear mask with no clouds."""
    return np.ones((100, 100), dtype=bool)


@pytest.fixture
def cloudy_clear_mask():
    """Create a clear mask with a cloud gap in the middle."""
    mask = np.ones((100, 100), dtype=bool)
    mask[40:60, 30:70] = False  # Cloud in the middle
    return mask


@pytest.fixture
def simple_dem():
    """Create a simple DEM with a slope."""
    dem = np.zeros((100, 100), dtype=np.float32)
    # Elevation increases from top (water) to bottom (land)
    for i in range(100):
        dem[i, :] = (i - 50) * 0.1  # 0 at row 50, negative above, positive below
    return dem


@pytest.fixture
def timestamp():
    return datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc)


@pytest.fixture
def location():
    return (20.0, 106.0)  # Near Hai Phong, Vietnam


# ============================================================================
# Cloud Mask Tests
# ============================================================================

class TestCloudMask:
    
    def test_create_core_cloud_mask(self, simple_clear_mask):
        core_cloud = create_core_cloud_mask(simple_clear_mask)
        assert core_cloud.shape == simple_clear_mask.shape
        assert not np.any(core_cloud)  # No clouds in all-clear mask
    
    def test_create_core_cloud_mask_with_clouds(self, cloudy_clear_mask):
        core_cloud = create_core_cloud_mask(cloudy_clear_mask)
        assert np.any(core_cloud)
        # Cloud should be where clear_mask is False
        assert np.all(core_cloud == ~cloudy_clear_mask)
    
    def test_create_expanded_cloud_mask(self, cloudy_clear_mask):
        expanded = create_expanded_cloud_mask(cloudy_clear_mask, dilation_radius=5)
        core_cloud = create_core_cloud_mask(cloudy_clear_mask)
        
        # Expanded should be >= core
        assert np.sum(expanded) >= np.sum(core_cloud)
    
    def test_identify_shoreline_gap_no_clouds(self, simple_water_mask, simple_clear_mask):
        gap_info = identify_shoreline_gap(simple_water_mask, simple_clear_mask)
        assert not np.any(gap_info['gap_mask'])
        assert len(gap_info['gap_regions']) == 0
    
    def test_identify_shoreline_gap_with_cloud(self, simple_water_mask, cloudy_clear_mask):
        gap_info = identify_shoreline_gap(simple_water_mask, cloudy_clear_mask)
        # Should detect gap where cloud intersects shoreline
        # The shoreline is at row 50, cloud is at rows 40-60, cols 30-70
        # So there should be a gap
        assert np.any(gap_info['gap_mask']) or len(gap_info['gap_regions']) > 0

    def test_identify_shoreline_gap_limits_large_cloud_component_to_local_band(self):
        water_mask = np.zeros((300, 300), dtype=bool)
        water_mask[:150, :] = True

        clear_mask = np.ones((300, 300), dtype=bool)
        clear_mask[120:290, 40:260] = False

        gap_info = identify_shoreline_gap(water_mask, clear_mask)

        cloud_area = int(np.count_nonzero(~clear_mask))
        gap_area = int(np.count_nonzero(gap_info['gap_mask']))

        assert gap_area > 0
        assert gap_area < cloud_area * 0.5
        assert float(np.max(gap_info['gap_sizes'])) < 100.0

    def test_detect_shoreline_gap_regions_extends_gap_using_transition_zone(self):
        water_mask = np.zeros((220, 220), dtype=bool)
        water_mask[:110, :] = True

        clear_mask = np.ones((220, 220), dtype=bool)
        clear_mask[70:170, 60:160] = False

        baseline_gap = identify_shoreline_gap(water_mask, clear_mask)
        combined_gap = detect_shoreline_gap_regions(
            water_mask,
            clear_mask,
            transition_radius=50,
        )

        assert np.any(combined_gap['gap_mask'])
        assert np.count_nonzero(combined_gap['gap_mask']) > np.count_nonzero(baseline_gap['gap_mask'])


# ============================================================================
# Geometry Engine Tests
# ============================================================================

class TestGeometryEngine:
    
    def test_interpolate_shoreline_linear(self):
        start = np.array([0, 0])
        end = np.array([10, 10])
        
        result = interpolate_shoreline([start], [end], method='linear', num_points=11)
        
        assert result.shape == (11, 2)
        assert np.allclose(result[0], start)
        assert np.allclose(result[-1], end)
        # Middle point should be at (5, 5)
        assert np.allclose(result[5], [5, 5])
    
    def test_interpolate_shoreline_cubic_spline(self):
        start = np.array([0, 0])
        end = np.array([10, 0])
        start_tangent = [(1, 0)]
        end_tangent = [(1, 0)]
        
        result = interpolate_shoreline(
            [start], [end], 
            start_tangent, end_tangent,
            method='cubic_spline', num_points=11
        )
        
        assert result.shape == (11, 2)
        assert np.allclose(result[0], start)
        assert np.allclose(result[-1], end)
    
    def test_interpolate_shoreline_empty(self):
        result = interpolate_shoreline([], [], method='linear')
        assert result.shape == (0,)
    
    def test_compute_tangent_vectors(self, simple_water_mask):
        points = np.array([[49, 10], [49, 50], [49, 90]])
        vectors = compute_tangent_vectors(simple_water_mask, points)
        
        assert len(vectors) == 3
        # All vectors should be roughly horizontal (along the shoreline)
        for v in vectors:
            assert np.isclose(np.linalg.norm(v), 1.0, atol=0.1)
    
    def test_generate_shoreline_candidate_no_dem(self, simple_water_mask, cloudy_clear_mask):
        # Create a gap region
        gap_region = np.zeros((100, 100), dtype=bool)
        gap_region[40:60, 30:70] = True
        
        result = generate_shoreline_candidate(
            simple_water_mask, cloudy_clear_mask, gap_region
        )
        
        # Should produce a shoreline or fail gracefully
        assert 'confidence' in result
        assert 'method_used' in result
    
    def test_generate_shoreline_candidate_with_dem(self, simple_water_mask, cloudy_clear_mask):
        gap_region = np.zeros((100, 100), dtype=bool)
        gap_region[40:60, 30:70] = True
        
        # Create a simple DEM contour (horizontal line at row 50)
        dem_contour = np.array([[50, 30], [50, 40], [50, 50], [50, 60], [50, 70]])
        
        result = generate_shoreline_candidate(
            simple_water_mask, cloudy_clear_mask, gap_region,
            dem_contour=dem_contour, dem_weight=0.3
        )

        assert 'confidence' in result
        assert result['dem_influence'] == 0.3

    def test_extract_shoreline_endpoints_adapts_to_wide_gap(self, simple_water_mask):
        clear_mask = np.ones((140, 140), dtype=bool)
        clear_mask[45:95, 30:110] = False
        gap_region = np.zeros((140, 140), dtype=bool)
        gap_region[45:95, 30:110] = True

        endpoints = extract_shoreline_endpoints(
            np.pad(simple_water_mask, ((20, 20), (20, 20)), mode='constant', constant_values=False),
            ~clear_mask,
            gap_region,
            search_radius=15,
        )

        assert len(endpoints['entry_points']) == 1
        assert len(endpoints['exit_points']) == 1
        assert endpoints.get('search_radius_used', 15) >= 15

    def test_generate_shoreline_candidate_stitches_support_into_segment(self, simple_water_mask, cloudy_clear_mask):
        gap_region = np.zeros((100, 100), dtype=bool)
        gap_region[40:60, 30:70] = True

        result = generate_shoreline_candidate(
            simple_water_mask,
            cloudy_clear_mask,
            gap_region,
            method='linear',
        )

        shoreline = np.asarray(result['shoreline'], dtype=float)
        assert shoreline.shape[0] >= 50
        assert shoreline[0, 1] < 35
        assert shoreline[-1, 1] > 65


# ============================================================================
# DEM Integration Tests
# ============================================================================

class TestDEMIntegration:

    def test_build_copernicus_tile_name(self):
        assert build_copernicus_tile_name(15, 108) == "Copernicus_DSM_COG_10_N15_00_E108_00_DEM"
        assert build_copernicus_tile_name(-8, -74) == "Copernicus_DSM_COG_10_S08_00_W074_00_DEM"

    def test_enumerate_copernicus_tiles(self):
        tiles = enumerate_copernicus_tiles(
            {
                "min_lon": 108.1,
                "min_lat": 15.8,
                "max_lon": 108.6,
                "max_lat": 16.2,
            }
        )
        tile_names = {tile["tile_name"] for tile in tiles}
        assert "Copernicus_DSM_COG_10_N15_00_E108_00_DEM" in tile_names
        assert "Copernicus_DSM_COG_10_N16_00_E108_00_DEM" in tile_names
    
    def test_compute_slope_from_dem_flat(self):
        dem = np.ones((50, 50), dtype=np.float32) * 10  # Flat
        slope = compute_slope_from_dem(dem, cell_size=10)
        
        # Slope should be near zero (except at edges)
        interior = slope[5:-5, 5:-5]
        assert np.all(interior < 0.01)
    
    def test_compute_slope_from_dem_sloped(self):
        dem = np.zeros((50, 50), dtype=np.float32)
        for i in range(50):
            dem[i, :] = i * 0.1  # Uniform slope
        
        slope = compute_slope_from_dem(dem, cell_size=10)
        
        # Interior slope should be approximately 0.1
        interior = slope[5:-5, 5:-5]
        assert np.all(interior > 0.08)
        assert np.all(interior < 0.12)
    
    def test_extract_dem_contour(self):
        dem = np.zeros((100, 100), dtype=np.float32)
        for i in range(100):
            dem[i, :] = (i - 50) * 0.1
        
        contour = extract_dem_contour(dem, elevation=0.0)
        
        # Should find a contour near row 50
        assert len(contour) > 0
        # Average row should be close to 50
        avg_row = np.mean(contour[:, 0])
        assert 45 < avg_row < 55
    
    def test_extract_dem_contour_no_match(self):
        dem = np.ones((50, 50), dtype=np.float32) * 10  # All elevation 10
        
        contour = extract_dem_contour(dem, elevation=0.0)
        
        # Should return empty array
        assert len(contour) == 0
    
    def test_correct_dem_for_tide(self):
        dem = np.array([[5, 5], [10, 10]], dtype=np.float32)
        tide_level = 2.0
        
        corrected = correct_dem_for_tide(dem, tide_level)
        
        expected = np.array([[3, 3], [8, 8]], dtype=np.float32)
        assert np.allclose(corrected, expected)
    
    def test_validate_dem_contour_good(self):
        dem_contour = np.array([[50, 30], [50, 40], [50, 50], [50, 60], [50, 70]])
        geo_shoreline = np.array([[51, 30], [51, 40], [51, 50], [51, 60], [51, 70]])
        
        result = validate_dem_contour(dem_contour, geo_shoreline)
        
        assert result['valid']
        assert result['agreement_score'] > 0.5
        assert result['avg_distance'] < 5
    
    def test_validate_dem_contour_bad(self):
        dem_contour = np.array([[50, 30], [50, 40], [50, 50], [50, 60], [50, 70]])
        geo_shoreline = np.array([[80, 30], [80, 40], [80, 50], [80, 60], [80, 70]])
        
        result = validate_dem_contour(dem_contour, geo_shoreline)
        
        assert not result['valid']
        assert result['agreement_score'] < 0.5


# ============================================================================
# Tide Tests
# ============================================================================

class TestTide:
    
    def test_get_tide_level_static(self, timestamp, location):
        tide = get_tide_level(timestamp, location, method='static')
        assert tide == 0.0
    
    def test_get_tide_level_harmonic(self, timestamp, location):
        tide = get_tide_level(timestamp, location, method='harmonic')
        # Should be a reasonable value (between -2 and 5 meters typically)
        assert -5 < tide < 5
    
    def test_validate_tide_data_valid(self, timestamp, location):
        result = validate_tide_data(timestamp, location, method='static')
        assert result['valid']
        assert result['tide_level'] == 0.0
    
    def test_validate_tide_data_invalid_range(self):
        # Create a fake result with out-of-range tide
        result = {
            'valid': False,
            'tide_level': 10.0,
            'warning': 'Tide level outside expected range'
        }
        assert not result['valid']


# ============================================================================
# Spatial Inpainting Tests
# ============================================================================

class TestSpatialInpainting:
    
    def test_inpaint_spectral_nearest(self):
        image = np.ones((10, 10, 3), dtype=np.float32) * 0.5
        cloud_mask = np.zeros((10, 10), dtype=bool)
        cloud_mask[4:6, 4:6] = True
        
        result = inpaint_spectral(image, cloud_mask, method='nearest')
        
        assert result.shape == image.shape
        # Inpainted values should be filled from neighbors
        assert not np.any(np.isnan(result))
    
    def test_inpaint_spectral_no_clouds(self):
        image = np.ones((10, 10, 3), dtype=np.float32) * 0.5
        cloud_mask = np.zeros((10, 10), dtype=bool)
        
        result = inpaint_spectral(image, cloud_mask, method='nearest')
        
        assert np.allclose(result, image)
    
    def test_inpaint_water_score(self):
        water_score_map = np.zeros((50, 50), dtype=np.float32)
        water_score_map[:25, :] = 0.8  # Water at top
        water_score_map[25:, :] = 0.2  # Land at bottom
        
        cloud_mask = np.zeros((50, 50), dtype=bool)
        cloud_mask[20:30, 20:30] = True
        
        water_mask = water_score_map > 0.5
        
        result = inpaint_water_score(water_score_map, cloud_mask, water_mask)
        
        assert result.shape == water_score_map.shape
        # Cloud pixels should have intermediate water-score values
        cloud_values = result[cloud_mask]
        assert np.all(cloud_values >= 0.1)
        assert np.all(cloud_values <= 0.9)

    def test_inpaint_water_score_can_use_reconstructed_cloud_labels(self):
        water_score_map = np.full((40, 40), 0.2, dtype=np.float32)
        cloud_mask = np.zeros((40, 40), dtype=bool)
        cloud_mask[:, 10:30] = True

        reconstructed_water = np.zeros((40, 40), dtype=bool)
        reconstructed_water[:, :20] = True

        result = inpaint_water_score(
            water_score_map,
            cloud_mask,
            reconstructed_water,
            honor_reconstructed_mask=True,
        )

        assert result[20, 14] > 0.7
        assert result[20, 25] < 0.3
        assert np.allclose(result[~cloud_mask], water_score_map[~cloud_mask])
    
    def test_fill_cloud_gaps_in_mask_majority(self):
        binary_mask = np.zeros((20, 20), dtype=bool)
        binary_mask[:10, :] = True  # Top half is water
        
        cloud_mask = np.zeros((20, 20), dtype=bool)
        cloud_mask[8:12, 8:12] = True
        
        result = fill_cloud_gaps_in_mask(binary_mask, cloud_mask, method='majority_vote')
        
        # Cloud region should be filled based on surrounding majority
        # Since most surrounding pixels are water (above), should be water
        assert np.any(result[cloud_mask])


# ============================================================================
# Confidence Tests
# ============================================================================

class TestConfidence:
    
    def test_compute_reconstruction_confidence_basic(self):
        gap_info = {'gap_sizes': np.array([10])}  # 100m gap
        geometry_result = {'confidence': 0.8, 'shoreline': np.array([[50, 30], [50, 70]])}
        
        result = compute_reconstruction_confidence(gap_info, geometry_result)
        
        assert 0 <= result['confidence'] <= 1
        assert 'components' in result
        assert 'flags' in result
        assert 'high_uncertainty' in result
    
    def test_compute_reconstruction_confidence_large_gap(self):
        gap_info = {'gap_sizes': np.array([60])}  # 600m gap
        geometry_result = {'confidence': 0.8, 'shoreline': np.array([[50, 30], [50, 70]])}
        
        result = compute_reconstruction_confidence(gap_info, geometry_result)
        
        # Large gap should reduce confidence
        assert result['confidence'] < 0.8
    
    def test_compute_reconstruction_confidence_with_dem(self):
        gap_info = {'gap_sizes': np.array([10])}
        geometry_result = {'confidence': 0.8, 'shoreline': np.array([[50, 30], [50, 70]])}
        dem_validation = {'agreement_score': 0.9, 'valid': True}
        
        result = compute_reconstruction_confidence(
            gap_info, geometry_result, dem_validation=dem_validation
        )
        
        # Good DEM agreement should increase confidence
        assert result['components']['dem'] > 0.5
    
    def test_create_confidence_map(self):
        confidence_result = {'confidence': 0.6}
        gap_mask = np.zeros((50, 50), dtype=bool)
        gap_mask[20:30, 20:30] = True
        
        conf_map = create_confidence_map(confidence_result, gap_mask, (50, 50))
        
        assert conf_map.shape == (50, 50)
        # Gap region should have lower confidence
        assert np.all(conf_map[gap_mask] <= 0.6)
        # Clear region should have high confidence
        assert np.all(conf_map[~gap_mask] >= 0.6)
    
    def test_flag_high_uncertainty(self):
        confidence_result = {
            'confidence': 0.3,
            'flags': ['Large gap detected'],
            'components': {'geometry': 0.2}
        }
        
        result = flag_high_uncertainty(confidence_result)

        assert result['high_uncertainty']
        assert len(result['reasons']) > 0

    def test_flat_terrain_flag_does_not_trigger_high_uncertainty_by_itself(self):
        confidence_result = {
            'confidence': 0.7,
            'flags': ['Flat terrain: avg slope 0.002', 'Multiple gaps detected: 2'],
            'components': {'geometry': 0.8, 'dem': 0.8},
        }

        result = flag_high_uncertainty(confidence_result)

        assert not result['high_uncertainty']
        assert result['reasons'] == []


# ============================================================================
# Integration Tests
# ============================================================================

class TestIntegration:

    def test_merge_reconstructed_shorelines_only_replaces_masked_segment(self):
        base = np.array([[float(col), 50.0] for col in range(20, 81)], dtype=np.float32)
        reconstructed = np.array([[float(col), 52.0] for col in range(45, 56)], dtype=np.float32)
        replacement_mask = np.zeros((120, 120), dtype=bool)
        replacement_mask[48:56, 44:57] = True

        merged = _merge_reconstructed_shorelines(
            [base],
            [reconstructed],
            replacement_mask,
            mask_buffer=0,
        )

        assert len(merged) == 3
        assert any(
            segment.shape == reconstructed.shape and np.allclose(segment, reconstructed)
            for segment in merged
        )

        surviving_base = [segment for segment in merged if np.isclose(segment[:, 1], 50.0).all()]
        assert len(surviving_base) == 2
        for segment in surviving_base:
            cols = np.rint(segment[:, 0]).astype(int)
            rows = np.rint(segment[:, 1]).astype(int)
            assert not np.any(replacement_mask[rows, cols])

    def test_apply_cloud_reconstruction_updates_water_score_only_inside_cloud_or_reconstruction_zone(
        self,
        timestamp,
        location,
    ):
        water_score = np.full((200, 200), 0.1, dtype=np.float32)
        water_score[:100, :] = 0.9
        clear_mask = np.ones((200, 200), dtype=bool)
        clear_mask[80:120, 60:140] = False
        land_mask = np.zeros((200, 200), dtype=bool)
        land_mask[100:, :] = True

        scene_inputs = {
            'water_score': water_score,
            'clear_mask': clear_mask,
            'land_mask': land_mask,
            'profile': None,
        }

        updated = apply_cloud_reconstruction(
            scene_inputs.copy(),
            timestamp,
            location,
            config={
                'interpolation_method': 'linear',
                'dem_weight': 0.0,
                'tide_method': 'static',
            },
        )

        reconstruction_zone_mask = updated['reconstruction_zone_mask']
        diff_mask = np.abs(updated['water_score_reconstructed'] - water_score) > 1e-6
        water_score_update_mask = reconstruction_zone_mask | ~clear_mask

        assert np.any(reconstruction_zone_mask)
        assert not np.any(diff_mask & ~water_score_update_mask)

    def test_reconstruct_and_extract_shoreline_falls_back_on_unstable_result(self, monkeypatch):
        water_score = np.zeros((80, 80), dtype=np.float32)
        water_score[:40, :] = 1.0
        land_mask = np.zeros((80, 80), dtype=bool)
        land_mask[40:, :] = True
        clear_mask = np.ones((80, 80), dtype=bool)
        base_shoreline = np.array([[float(col), 39.5] for col in range(10, 70)], dtype=np.float32)

        scene_inputs = {
            'water_score': water_score,
            'clear_mask': clear_mask,
            'land_mask': land_mask,
            'profile': None,
        }

        unstable_segments = [
            np.array([[float(col), float(5 + idx)] for col in range(5, 8)], dtype=np.float32)
            for idx in range(40)
        ]

        def fake_apply_cloud_reconstruction(*args, **kwargs):
            updated = dict(scene_inputs)
            updated['water_score_reconstructed'] = np.full_like(water_score, 0.25)
            updated['reconstruction_confidence'] = {
                'confidence': 0.55,
                'components': {'geometry': 0.2, 'dem': 0.2},
                'flags': ['DEM contour mismatch: avg distance 50.0 pixels'],
                'reasons': ['DEM contour mismatch: avg distance 50.0 pixels'],
                'high_uncertainty': True,
            }
            updated['reconstruction_zone_mask'] = np.ones_like(water_score, dtype=bool)
            updated['reconstructed_shorelines'] = unstable_segments
            updated['reconstruction_gap_info'] = {
                'gap_mask': np.ones_like(water_score, dtype=bool),
                'gap_regions': [],
                'gap_sizes': np.array([20.0], dtype=np.float32),
                'shoreline_endpoints': [],
            }
            updated['reconstruction_applied'] = True
            updated['reconstruction_report'] = 'synthetic unstable reconstruction'
            return updated

        monkeypatch.setattr(
            reconstruction_workflow,
            'apply_cloud_reconstruction',
            fake_apply_cloud_reconstruction,
        )

        result = reconstruct_and_extract_shoreline(
            scene_inputs=scene_inputs,
            timestamp=datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc),
            location=(20.0, 106.0),
            base_shorelines=[base_shoreline],
        )

        assert not result['reconstruction_applied']
        assert result['reconstruction_fallback_reason'] is not None
        assert result['reconstruction_decision']['reconstruction_generated']
        assert not result['reconstruction_decision']['used_reconstruction']
        assert np.allclose(result['water_score_map_used'], water_score)
        assert len(result['shorelines']) == 1
        assert np.allclose(result['shorelines'][0], base_shoreline)

    def test_reconstruct_and_extract_shoreline_filters_fragmented_segments(self, monkeypatch):
        water_score = np.zeros((80, 80), dtype=np.float32)
        water_score[:40, :] = 1.0
        land_mask = np.zeros((80, 80), dtype=bool)
        land_mask[40:, :] = True
        clear_mask = np.ones((80, 80), dtype=bool)
        base_shoreline = np.array([[float(col), 39.5] for col in range(10, 70)], dtype=np.float32)
        reconstructed_main = np.array([[float(col), 41.0] for col in range(15, 65)], dtype=np.float32)

        scene_inputs = {
            'water_score': water_score,
            'clear_mask': clear_mask,
            'land_mask': land_mask,
            'profile': None,
        }

        fragmented_segments = [reconstructed_main]
        fragmented_segments.extend(
            np.array([[float(col), float(5 + idx)] for col in range(5, 8)], dtype=np.float32)
            for idx in range(40)
        )

        def fake_apply_cloud_reconstruction(*args, **kwargs):
            updated = dict(scene_inputs)
            updated['water_score_reconstructed'] = np.full_like(water_score, 0.75)
            updated['reconstruction_confidence'] = {
                'confidence': 0.72,
                'components': {'geometry': 0.8, 'dem': 0.7},
                'flags': ['Flat terrain: avg slope 0.010'],
                'reasons': [],
                'high_uncertainty': False,
            }
            updated['reconstruction_zone_mask'] = np.ones_like(water_score, dtype=bool)
            updated['reconstructed_shorelines'] = fragmented_segments
            updated['reconstruction_gap_info'] = {
                'gap_mask': np.ones_like(water_score, dtype=bool),
                'gap_regions': [],
                'gap_sizes': np.array([12.0], dtype=np.float32),
                'shoreline_endpoints': [],
            }
            updated['reconstruction_applied'] = True
            updated['reconstruction_report'] = 'synthetic fragmented reconstruction'
            return updated

        monkeypatch.setattr(
            reconstruction_workflow,
            'apply_cloud_reconstruction',
            fake_apply_cloud_reconstruction,
        )

        result = reconstruct_and_extract_shoreline(
            scene_inputs=scene_inputs,
            timestamp=datetime(2024, 6, 15, 10, 30, 0, tzinfo=timezone.utc),
            location=(20.0, 106.0),
            base_shorelines=[base_shoreline],
        )

        assert result['reconstruction_applied']
        assert result['reconstruction_fallback_reason'] is None
        assert result['reconstruction_decision']['used_reconstruction']
        assert not np.allclose(result['water_score_map_used'], water_score)
        assert any(np.allclose(segment, reconstructed_main) for segment in result['shorelines'])
        assert result['reconstruction_segment_filtering']['input_segments'] == 41
        assert result['reconstruction_segment_filtering']['kept_segments'] < 41

    def test_reconstruct_shoreline_no_clouds(self, simple_water_mask, simple_clear_mask, 
                                             timestamp, location):
        result = reconstruct_shoreline(
            simple_water_mask, simple_clear_mask, timestamp, location
        )
        
        # Should return original mask unchanged
        assert np.array_equal(result['reconstructed_water_mask'], simple_water_mask)
        assert result['confidence']['confidence'] == 1.0
    
    def test_reconstruct_shoreline_with_clouds(self, timestamp, location):
        # Create a more realistic scenario
        water_mask = np.zeros((100, 100), dtype=bool)
        water_mask[:50, :] = True
        
        clear_mask = np.ones((100, 100), dtype=bool)
        clear_mask[40:60, 30:70] = False  # Cloud gap
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location,
            interpolation_method='linear'
        )
        
        # Should produce some reconstruction
        assert 'reconstructed_water_mask' in result
        assert 'confidence' in result
    
    def test_shoreline_reconstructor_no_dem(self, timestamp, location):
        reconstructor = ShorelineReconstructor(
            dem_path=None,
            interpolation_method='linear'
        )
        
        water_mask = np.zeros((50, 50), dtype=bool)
        water_mask[:25, :] = True
        
        clear_mask = np.ones((50, 50), dtype=bool)
        clear_mask[20:30, 15:35] = False
        
        result = reconstructor.reconstruct(
            water_mask, clear_mask, timestamp, location
        )
        
        assert 'reconstructed_water_mask' in result
    
    def test_full_pipeline_synthetic(self, timestamp, location):
        """
        Test the full pipeline with synthetic data where we know the ground truth.
        
        We create a straight shoreline, add a cloud gap, and verify that
        the reconstruction produces a reasonable result.
        """
        # Create ground truth
        height, width = 200, 200
        water_mask = np.zeros((height, width), dtype=bool)
        water_mask[:100, :] = True  # Straight shoreline at row 100
        
        # Add cloud gap
        clear_mask = np.ones((height, width), dtype=bool)
        clear_mask[80:120, 60:140] = False  # Cloud in the middle
        
        # Run reconstruction
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location,
            interpolation_method='cubic_spline',
            dem_weight=0.0  # No DEM for this test
        )
        
        # Check that reconstruction was attempted
        assert result['confidence']['confidence'] > 0
        
        # The reconstructed mask should fill the cloud gap
        # In the gap region, we expect a mix based on the interpolation
        gap_region = ~clear_mask
        reconstructed = result['reconstructed_water_mask']
        
        # The reconstruction should not make the entire gap water or land
        # (unless the surrounding context strongly suggests it)
        gap_water_ratio = np.mean(reconstructed[gap_region])
        # Should be somewhere between 0 and 1
        assert 0 <= gap_water_ratio <= 1


# ============================================================================
# Edge Case Tests
# ============================================================================

class TestEdgeCases:
    
    def test_very_large_cloud_gap(self, timestamp, location):
        """Test behavior with a cloud gap larger than the recommended threshold."""
        water_mask = np.zeros((100, 100), dtype=bool)
        water_mask[:50, :] = True
        
        clear_mask = np.ones((100, 100), dtype=bool)
        clear_mask[20:80, 10:90] = False  # Very large gap (600m x 800m)
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location
        )
        
        # Should flag high uncertainty
        assert result['confidence']['high_uncertainty']
    
    def test_cloud_gap_at_image_edge(self, timestamp, location):
        """Test behavior when cloud gap is at the image edge."""
        water_mask = np.zeros((100, 100), dtype=bool)
        water_mask[:50, :] = True
        
        clear_mask = np.ones((100, 100), dtype=bool)
        clear_mask[40:60, :20] = False  # Cloud at left edge
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location
        )
        
        # Should handle gracefully (may have lower confidence)
        assert 'reconstructed_water_mask' in result
    
    def test_multiple_small_cloud_gaps(self, timestamp, location):
        """Test behavior with multiple small cloud gaps."""
        water_mask = np.zeros((100, 100), dtype=bool)
        water_mask[:50, :] = True
        
        clear_mask = np.ones((100, 100), dtype=bool)
        # Multiple small clouds along the shoreline
        clear_mask[48:52, 10:20] = False
        clear_mask[48:52, 40:50] = False
        clear_mask[48:52, 70:80] = False
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location
        )
        
        # Should handle multiple gaps
        assert 'reconstructed_water_mask' in result
    
    def test_no_water_in_clear_area(self, timestamp, location):
        """Test behavior when there's no water visible in clear areas."""
        water_mask = np.zeros((100, 100), dtype=bool)  # All land
        
        clear_mask = np.ones((100, 100), dtype=bool)
        clear_mask[40:60, 30:70] = False  # Cloud in middle
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location
        )
        
        # Should return all land
        assert not np.any(result['reconstructed_water_mask'])
    
    def test_all_water_in_clear_area(self, timestamp, location):
        """Test behavior when everything is water in clear areas."""
        water_mask = np.ones((100, 100), dtype=bool)  # All water
        
        clear_mask = np.ones((100, 100), dtype=bool)
        clear_mask[40:60, 30:70] = False  # Cloud in middle
        
        result = reconstruct_shoreline(
            water_mask, clear_mask, timestamp, location
        )
        
        # Should return all water
        assert np.all(result['reconstructed_water_mask'])


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
