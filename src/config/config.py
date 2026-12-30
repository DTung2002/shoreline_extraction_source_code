DEFAULT_WATER_SCORE_LEVEL = 0.5
DEFAULT_AWEI_CONFIG = {
    "variant": "AWEI_sh",
    "threshold": 0.0,
    "score_scale": 12.0,
}
DEFAULT_UPSAMPLE = 3
DEFAULT_MAX_SHORELINE_SEGMENTS = 64
DEFAULT_CLOUD_EXCLUSION_BUFFER_PX = 0
DEFAULT_COMPARISON_MIN_SHORELINE_LENGTH_PX = 40
DEFAULT_COMPARISON_PRUNE_SIGMA = 30
DEFAULT_COMPARISON_CLOUD_EDGE_FILTER = {
    "enabled": True,
    "max_segment_points": 180,
    "edge_distance_px": 3.0,
    "min_edge_ratio": 0.45,
}

DEFAULT_SLOPE_LOGIT_CONFIG = {
    "enabled": False,
    "weight": 0.5,
    "slope_threshold_deg": 18.0,
    "elevation_threshold_m": 8.0,
    "max_penalty": 4.0,
}

DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG = {
    "enabled": False,
    "tide_method": "auto",
    "target_datum_m": 0.0,
    "reference_tide_normalization_enabled": True,
    # GLO-30 is retained for elevation filtering and normal orientation, but
    # its pixel-scale gradient is too coarse/noisy to be the default beach
    # slope in x = delta_z / slope.  Use the empirical Da Nang mid-point by
    # default; set this to "dem" for a legacy DEM-slope run.
    "slope_source": "fixed",
    "beach_slope_percent": 2.25,
    "beach_slope_reference_range_percent": [1.5, 3.0],
    "min_slope_percent": 1.0,
    "max_shift_m": 250.0,
    "max_reference_elevation_m": 20.0,
    "shift_smoothing_sigma_vertices": 3.0,
    "robust_slope_window_px": 2,
    "robust_slope_percentile": 50.0,
}

DEFAULT_TEMPORAL_REFERENCE_CONFIG = {
    "max_reference_tide_delta_m": 1.0,
    "awei_candidate_guide": {
        "missing_distance_px": 25.0,
        "allow_clear_supplement": True,
        "max_endpoint_distance_m": 650.0,
        "max_bridge_length_m": 3000.0,
        "min_cloud_bridge_ratio": 0.05,
        "post_supplement_max_bridge_length_m": 2600.0,
        "post_supplement_min_cloud_ratio": 0.04,
        "clear_supplement_openness_radius_px": 70,
        "clear_supplement_min_mean_water_fraction": 0.30,
    },
    "post_preservation_guide": {
        "missing_distance_px": 45.0,
        "allow_clear_supplement": True,
        "max_endpoint_distance_m": 650.0,
        "max_bridge_length_m": 3000.0,
        "min_cloud_bridge_ratio": 0.05,
        "post_supplement_max_bridge_length_m": 2600.0,
        "post_supplement_min_cloud_ratio": 0.04,
        "clear_supplement_openness_radius_px": 70,
        "clear_supplement_min_mean_water_fraction": 0.30,
    },
    "final_gap_bridge": {
        "cloud_influence_buffer_px": 18,
    },
    "temporal_candidate_min_points_after_bridge": 700,
}

DEFAULT_SHORELINE_REFINEMENT_CONFIG = {
    "enabled": False,
    "simplify_tolerance_px": 1.0,
    "smoothing_sigma": 1.0,
    "clear_anchor_enabled": True,
    "clear_anchor_max_distance_px": 6.0,
    "clear_anchor_strength": 0.85,
    "clear_anchor_cloud_buffer_px": 5,
    "land_boundary_guard_enabled": True,
    "land_boundary_max_snap_distance_px": 20.0,
    "final_regularization_clear_anchor_cloud_buffer_px": 12,
    "final_regularization_clear_guard_enabled": True,
    "final_regularization_max_clear_anchor_mae_px": 7.5,
    "final_regularization_max_clear_anchor_mae_increase_px": 4.0,
    "final_regularization_reference_alignment_slack_px": 0.25,
    "final_regularization_min_reference_alignment_improvement_px": 1.0,
    "min_points": 16,
    "min_output_points": 8,
    "max_join_gap_m": 180.0,
    "max_join_angle_deg": 75.0,
    "min_cloud_bridge_ratio": 0.25,
    "bridge_step_px": 1.0,
    "adaptive_join_enabled": True,
    "adaptive_join_percentile": 90.0,
    "adaptive_join_scale": 1.1,
    "max_adaptive_join_gap_m": 1200.0,
    "reconstructed_max_join_angle_deg": 105.0,
    "reconstructed_min_cloud_bridge_ratio": 0.05,
}

DEFAULT_AOI_GEOJSON = {"type":"Polygon","coordinates":[[[108.347168,16.039877],[108.099976,16.039877],[108.099976,16.186317],[108.347168,16.186317],[108.347168,16.039877]]]}
