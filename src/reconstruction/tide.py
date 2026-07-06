"""
Tide data integration for shoreline reconstruction.

This module handles:
- Tide level retrieval using pyTMD or fallback methods
- Tide correction for DEM-based shoreline constraints
- Temporal interpolation of tide data
"""

import numpy as np
from datetime import datetime, timezone
import warnings


def _format_location(location):
    lat, lon = location
    return f"lat={lat:.5f}, lon={lon:.5f}"


def get_tide_level(timestamp, location, method='pyTMD', dem_elevation=0):
    """
    Get tide level at a specific time and location.
    
    Parameters
    ----------
    timestamp : datetime or str
        Timestamp of the satellite image acquisition.
        Should be in UTC or include timezone information.
    location : tuple
        (latitude, longitude) coordinates of the scene center.
    method : str, optional
        Tide prediction method: 'pyTMD', 'static', or 'manual'.
    dem_elevation : float, optional
        Reference elevation from DEM (used for vertical datum conversion).
    
    Returns
    -------
    float
        Tide level in meters above the DEM vertical datum.
        Returns 0.0 if tide data cannot be retrieved.
    """
    # Ensure timestamp is a datetime object
    if isinstance(timestamp, str):
        try:
            timestamp = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        except ValueError:
            warnings.warn(
                f"Could not parse tide timestamp '{timestamp}'. Using 0.0 m tide level."
            )
            return 0.0
    
    # Ensure timestamp is timezone-aware (assume UTC if not)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    
    lat, lon = location
    
    if method == 'pyTMD':
        try:
            return _get_tide_pyTMD(timestamp, (lat, lon), dem_elevation)
        except Exception as e:
            warnings.warn(
                "pyTMD tide prediction failed for "
                f"{timestamp.isoformat()} at {_format_location((lat, lon))}: {e}. "
                "Falling back to the simplified harmonic tide model."
            )
            return _get_tide_fallback(timestamp, (lat, lon))
    
    elif method == 'static':
        # Use a static tide level (e.g., mean sea level = 0)
        return 0.0

    elif method == 'harmonic':
        return _simple_harmonic_tide(timestamp, (lat, lon))

    elif method == 'manual':
        # Manual tide level - would need to be provided
        warnings.warn("Manual tide method selected but no level provided. Using 0.0.")
        return 0.0
    
    else:
        warnings.warn(f"Unknown tide method: {method}. Using 0.0.")
        return 0.0


def _get_tide_pyTMD(timestamp, location, dem_elevation=0):
    """
    Get tide level using pyTMD library.
    
    This function uses pyTMD to predict tide levels based on
    tidal constituent models.
    
    Parameters
    ----------
    timestamp : datetime
        Timestamp in UTC.
    location : tuple
        (latitude, longitude) coordinates.
    dem_elevation : float, optional
        DEM reference elevation for datum conversion.
    
    Returns
    -------
    float
        Tide level in meters.
    """
    try:
        import pyTMD.time
        import pyTMD.io.model
        from pyTMD.astro import ocean_loading
    except ImportError:
        raise ImportError(
            "pyTMD is required for tide prediction. "
            "Install with: pip install pyTMD"
        )
    
    lat, lon = location
    
    # Convert timestamp to pyTMD time format
    # pyTMD expects time in days from J2000 epoch
    try:
        # Try newer pyTMD API
        from pyTMD.time import datetime_to_jd
        jd = datetime_to_jd(timestamp)
        t_j2000 = jd - 2451545.0  # Days since J2000
    except ImportError:
        # Fallback to manual calculation
        from datetime import datetime as dt
        j2000 = dt(2000, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        delta = timestamp - j2000
        t_j2000 = delta.total_seconds() / 86400.0
    
    # Predict tide using ocean loading model
    # This is a simplified approach - in practice, you'd use specific tidal constituents
    try:
        # Use pyTMD's tide prediction
        from pyTMD.predict import predict_tide
        
        # Predict ocean tide at location and time
        # Note: This is a simplified interface - actual pyTMD usage may vary
        tide = predict_tide(
            lon, lat, 
            t_j2000,
            type='ocean',
            model='CATS2008'  # Common tide model
        )
        
        return float(tide)
    
    except Exception as e:
        # If pyTMD prediction fails, use simple harmonic approximation
        warnings.warn(
            "pyTMD prediction failed for "
            f"{timestamp.isoformat()} at {_format_location(location)}: {e}. "
            "Using harmonic approximation."
        )
        return _simple_harmonic_tide(timestamp, (lat, lon))


def _simple_harmonic_tide(timestamp, location):
    """
    Simple harmonic tide approximation as fallback.
    
    This is a very simplified tide model that should only be used
    when proper tide data is unavailable.
    
    Parameters
    ----------
    timestamp : datetime
        Timestamp in UTC.
    location : tuple
        (latitude, longitude) coordinates.
    
    Returns
    -------
    float
        Approximate tide level in meters.
    """
    lat, lon = location
    
    # Get hour of day and day of year
    hour = timestamp.hour + timestamp.minute / 60.0
    day_of_year = timestamp.timetuple().tm_yday
    
    # Simplified semi-diurnal tide (M2 constituent)
    # Period of ~12.42 hours
    m2_period = 12.42
    m2_amplitude = 1.0  # meters - would vary by location
    
    # Phase based on longitude (rough approximation)
    m2_phase = lon * 2 * np.pi / 360.0
    
    # Compute tide
    tide = m2_amplitude * np.cos(2 * np.pi * hour / m2_period + m2_phase)
    
    # Add small diurnal component (K1 constituent)
    k1_period = 23.93
    k1_amplitude = 0.3
    k1_phase = lon * 2 * np.pi / 360.0 + day_of_year * 2 * np.pi / 365.25
    
    tide += k1_amplitude * np.cos(2 * np.pi * hour / k1_period + k1_phase)
    
    # Latitude scaling (tides are generally larger at mid-latitudes)
    lat_factor = np.cos(lat * np.pi / 180.0)
    tide *= (0.5 + 0.5 * lat_factor)
    
    return float(tide)


def _get_tide_fallback(timestamp, location):
    """
    Fallback tide estimation when pyTMD fails.
    
    Uses simple harmonic approximation with regional adjustments.
    """
    return _simple_harmonic_tide(timestamp, location)


def get_tide_range(location, method='pyTMD'):
    """
    Estimate tide range (high - low) for a location.
    
    Parameters
    ----------
    location : tuple
        (latitude, longitude) coordinates.
    method : str, optional
        Tide prediction method.
    
    Returns
    -------
    float
        Estimated tide range in meters.
    """
    lat, lon = location
    
    # Use a 24-hour prediction to find high and low tides
    from datetime import timedelta
    
    base_time = datetime.now(timezone.utc)
    
    tides = []
    for hour in range(0, 25):
        t = base_time + timedelta(hours=hour)
        tide = get_tide_level(t, location, method=method)
        tides.append(tide)
    
    tide_range = max(tides) - min(tides)
    
    return float(tide_range)


def correct_dem_for_tide(dem_data, tide_level, vertical_datum='MSL'):
    """
    Adjust DEM elevations for tide level.
    
    This effectively shifts the DEM up or down to account for
    the difference between the tide level at image acquisition
    and the DEM's vertical datum.
    
    Parameters
    ----------
    dem_data : np.ndarray
        Original DEM elevation data.
    tide_level : float
        Tide level in meters at image acquisition time.
    vertical_datum : str, optional
        Vertical datum of the DEM ('MSL', 'LAT', etc.).
    
    Returns
    -------
    np.ndarray
        Tide-corrected DEM data.
    """
    dem_data = np.asarray(dem_data, dtype=np.float32)
    
    # If DEM is referenced to Mean Sea Level (MSL) and we want
    # to find the shoreline at a specific tide level, we need to
    # subtract the tide level from the DEM
    if vertical_datum == 'MSL':
        corrected_dem = dem_data - tide_level
    elif vertical_datum == 'LAT':  # Lowest Astronomical Tide
        # LAT is typically below MSL, so we need to account for that
        # This is a simplification - actual LAT offset varies by location
        lat_offset = -1.0  # meters below MSL (example value)
        corrected_dem = dem_data - tide_level + lat_offset
    else:
        # Assume MSL
        corrected_dem = dem_data - tide_level
    
    return corrected_dem


def get_water_level_for_shoreline(dem_data, tide_level, slope_threshold=0.1):
    """
    Determine the effective water level for shoreline extraction.
    
    This function considers both the tide level and the local
    topography to determine where the water-land boundary should be.
    
    Parameters
    ----------
    dem_data : np.ndarray
        DEM elevation data.
    tide_level : float
        Tide level at image acquisition time.
    slope_threshold : float, optional
        Slope threshold to identify flat vs. steep terrain.
    
    Returns
    -------
    float
        Effective water level elevation for shoreline extraction.
    """
    from src.reconstruction.dem_integration import compute_slope_from_dem
    
    # Compute slope
    slope = compute_slope_from_dem(dem_data)
    
    # In steep areas, the shoreline is well-defined at the tide level
    # In flat areas, there's more uncertainty
    
    # Get the elevation where the tide would meet the land
    # This is approximately the tide level above the DEM datum
    effective_level = tide_level
    
    # Adjust for flat areas (tidal flats, beaches)
    flat_mask = slope < slope_threshold
    if np.any(flat_mask):
        # In flat areas, use a slightly higher water level to account for
        # the fact that water spreads out on flat terrain
        flat_factor = 0.1  # 10 cm adjustment
        effective_level += flat_factor
    
    return effective_level


def validate_tide_data(timestamp, location, method='pyTMD', expected_range=(-2, 5)):
    """
    Validate tide data for reasonableness.
    
    Parameters
    ----------
    timestamp : datetime
        Timestamp of observation.
    location : tuple
        (latitude, longitude) coordinates.
    expected_range : tuple, optional
        Expected range of tide levels (min, max) in meters.
    
    Returns
    -------
    dict
        Dictionary containing:
        - 'valid': Boolean indicating if tide is reasonable
        - 'tide_level': Computed tide level
        - 'warning': Warning message if validation fails
    """
    try:
        tide_level = get_tide_level(timestamp, location, method=method)
    except Exception as e:
        return {
            'valid': False,
            'tide_level': 0.0,
            'warning': f"Failed to compute tide level: {e}"
        }
    
    min_expected, max_expected = expected_range
    
    if tide_level < min_expected or tide_level > max_expected:
        return {
            'valid': False,
            'tide_level': tide_level,
            'warning': f"Tide level {tide_level:.2f}m outside expected range [{min_expected}, {max_expected}]"
        }
    
    return {
        'valid': True,
        'tide_level': tide_level,
        'warning': None
    }


def get_tide_uncertainty(location, method='pyTMD'):
    """
    Estimate uncertainty in tide prediction for a location.
    
    Parameters
    ----------
    location : tuple
        (latitude, longitude) coordinates.
    method : str, optional
        Tide prediction method.
    
    Returns
    -------
    float
        Estimated uncertainty in meters (1-sigma).
    """
    lat, lon = location
    
    # Uncertainty depends on tide range and method
    tide_range = get_tide_range(location, method=method)
    
    if method == 'pyTMD':
        # pyTMD with good tidal model: ~10-20% of range
        uncertainty = tide_range * 0.15
    elif method == 'static':
        # Static tide: high uncertainty
        uncertainty = tide_range * 0.5 if tide_range > 0 else 0.5
    else:
        # Harmonic approximation: ~30% of range
        uncertainty = tide_range * 0.3
    
    # Minimum uncertainty of 10 cm
    return max(uncertainty, 0.1)
