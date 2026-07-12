"""
Tide data integration for shoreline reconstruction.

This module handles:
- Tide level retrieval using pyTMD or fallback methods
- Tide correction for DEM-based shoreline constraints
- Temporal interpolation of tide data
"""

import csv
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import warnings

import numpy as np
import requests


OPEN_METEO_MARINE_API_URL = "https://marine-api.open-meteo.com/v1/marine"
DEFAULT_TIDE_OBSERVATION_CSV_ENV = "TIDE_OBSERVATION_CSV"
DEFAULT_TIDE_TIMEOUT_SECONDS = 30
OPEN_METEO_MARINE_HOURLY_VARIABLES = (
    "sea_level_height_msl",
    "wave_height",
    "wave_period",
    "wave_direction",
    "wind_wave_height",
    "swell_wave_height",
    "ocean_current_velocity",
)


def _parse_timestamp(timestamp):
    if isinstance(timestamp, str):
        try:
            timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"Could not parse tide timestamp '{timestamp}'.") from exc

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _format_location(location):
    lat, lon = location
    return f"lat={lat:.5f}, lon={lon:.5f}"


def get_tide_level(timestamp, location, method='auto', dem_elevation=0):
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
        Tide prediction method: 'auto', 'open_meteo', 'pyTMD', 'harmonic',
        'static', 'csv', or 'manual'.
    dem_elevation : float, optional
        Reference elevation from DEM (used for vertical datum conversion).
    
    Returns
    -------
    float
        Tide level in meters above the DEM vertical datum.
        Returns 0.0 if tide data cannot be retrieved.
    """
    return float(get_tide_prediction(timestamp, location, method=method, dem_elevation=dem_elevation)["tide_level"])


def get_tide_prediction(timestamp, location, method='auto', dem_elevation=0, observation_csv=None):
    """
    Get tide level and provenance metadata for one timestamp/location.
    """
    timestamp = _parse_timestamp(timestamp)
    lat, lon = location
    requested_method = method or "auto"
    method = requested_method.lower()
    observation_csv = observation_csv or os.environ.get(DEFAULT_TIDE_OBSERVATION_CSV_ENV)

    if method == "auto":
        errors = []
        if observation_csv:
            try:
                prediction = _get_tide_from_observation_csv(timestamp, observation_csv)
                prediction["requested_method"] = requested_method
                return prediction
            except Exception as exc:
                errors.append(f"csv: {exc}")
        try:
            prediction = _get_tide_open_meteo(timestamp, (lat, lon))
            prediction["requested_method"] = requested_method
            prediction["auto_fallback_errors"] = errors
            return prediction
        except Exception as exc:
            errors.append(f"open_meteo: {exc}")
        try:
            tide_level = _get_tide_pyTMD(timestamp, (lat, lon), dem_elevation)
            return {
                "tide_level": float(tide_level),
                "source": "pyTMD",
                "source_quality": "high",
                "reference_datum": "model_datum",
                "fallback_used": False,
                "warning": None,
                "requested_method": requested_method,
                "auto_fallback_errors": errors,
            }
        except Exception as e:
            errors.append(f"pyTMD: {e}")
        tide_level = _simple_harmonic_tide(timestamp, (lat, lon))
        return {
            "tide_level": float(tide_level),
            "source": "harmonic_fallback",
            "source_quality": "low",
            "reference_datum": "approximate_msl",
            "fallback_used": True,
            "warning": "No high/medium quality tide source was available; using simplified harmonic fallback.",
            "requested_method": requested_method,
            "auto_fallback_errors": errors,
        }

    if method in ("csv", "observed_csv", "observation_csv"):
        if not observation_csv:
            raise ValueError(
                f"No observation CSV configured. Set {DEFAULT_TIDE_OBSERVATION_CSV_ENV} or pass observation_csv."
            )
        prediction = _get_tide_from_observation_csv(timestamp, observation_csv)
        prediction["requested_method"] = requested_method
        return prediction

    if method in ("open_meteo", "openmeteo", "marine_api"):
        prediction = _get_tide_open_meteo(timestamp, (lat, lon))
        prediction["requested_method"] = requested_method
        return prediction

    if method in ("pytmd", "pytmd_model"):
        try:
            tide_level = _get_tide_pyTMD(timestamp, (lat, lon), dem_elevation)
            return {
                "tide_level": float(tide_level),
                "source": "pyTMD",
                "source_quality": "high",
                "reference_datum": "model_datum",
                "fallback_used": False,
                "warning": None,
                "requested_method": requested_method,
            }
        except Exception as e:
            warnings.warn(
                "pyTMD tide prediction failed for "
                f"{timestamp.isoformat()} at {_format_location((lat, lon))}: {e}. "
                "Falling back to the simplified harmonic tide model."
            )
            return {
                "tide_level": float(_get_tide_fallback(timestamp, (lat, lon))),
                "source": "harmonic_fallback",
                "source_quality": "low",
                "reference_datum": "approximate_msl",
                "fallback_used": True,
                "warning": f"pyTMD failed; using simplified harmonic fallback: {e}",
                "requested_method": requested_method,
            }

    if method == 'static':
        # Use a static tide level (e.g., mean sea level = 0)
        return {
            "tide_level": 0.0,
            "source": "static",
            "source_quality": "low",
            "reference_datum": "assumed_msl",
            "fallback_used": False,
            "warning": "Static 0.0 m tide level is an approximation.",
            "requested_method": requested_method,
        }

    if method == 'harmonic':
        return {
            "tide_level": float(_simple_harmonic_tide(timestamp, (lat, lon))),
            "source": "harmonic",
            "source_quality": "low",
            "reference_datum": "approximate_msl",
            "fallback_used": False,
            "warning": "Simplified harmonic tide is approximate and should not be used for final accuracy claims.",
            "requested_method": requested_method,
        }

    if method == 'manual':
        # Manual tide level - would need to be provided
        warnings.warn("Manual tide method selected but no level provided. Using 0.0.")
        return {
            "tide_level": 0.0,
            "source": "manual_missing",
            "source_quality": "low",
            "reference_datum": "unknown",
            "fallback_used": True,
            "warning": "Manual tide method selected but no level was provided.",
            "requested_method": requested_method,
        }

    warnings.warn(f"Unknown tide method: {requested_method}. Using 0.0.")
    return {
        "tide_level": 0.0,
        "source": "unknown_method",
        "source_quality": "low",
        "reference_datum": "unknown",
        "fallback_used": True,
        "warning": f"Unknown tide method: {requested_method}.",
        "requested_method": requested_method,
    }


def _parse_csv_time(value):
    return _parse_timestamp(str(value).strip())


def _get_tide_from_observation_csv(timestamp, csv_path):
    csv_path = Path(csv_path)
    if not csv_path.exists():
        raise FileNotFoundError(f"Tide observation CSV not found: {csv_path}")

    records = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("Observation CSV has no header row.")
        field_lookup = {field.lower().strip(): field for field in reader.fieldnames}
        time_field = next(
            (field_lookup[name] for name in ("timestamp", "time", "datetime", "date_time") if name in field_lookup),
            None,
        )
        level_field = next(
            (
                field_lookup[name]
                for name in ("tide_level_m", "tide_m", "sea_level_m", "water_level_m", "value")
                if name in field_lookup
            ),
            None,
        )
        if time_field is None or level_field is None:
            raise ValueError(
                "Observation CSV must include a timestamp/time column and a tide_level_m/tide_m/sea_level_m column."
            )
        for row in reader:
            if not row.get(time_field) or not row.get(level_field):
                continue
            records.append((_parse_csv_time(row[time_field]), float(row[level_field])))

    if len(records) < 2:
        raise ValueError("Observation CSV must contain at least two valid tide records for interpolation.")

    records.sort(key=lambda item: item[0])
    if timestamp < records[0][0] or timestamp > records[-1][0]:
        raise ValueError(
            f"Requested timestamp {timestamp.isoformat()} is outside observation range "
            f"{records[0][0].isoformat()} to {records[-1][0].isoformat()}."
        )

    sample_times = np.array([item[0].timestamp() for item in records], dtype=np.float64)
    sample_levels = np.array([item[1] for item in records], dtype=np.float64)
    tide_level = float(np.interp(timestamp.timestamp(), sample_times, sample_levels))
    return {
        "tide_level": tide_level,
        "source": "observed_csv",
        "source_quality": "high",
        "reference_datum": "csv_datum",
        "fallback_used": False,
        "warning": None,
        "source_detail": str(csv_path),
    }


def _get_tide_open_meteo(timestamp, location):
    lat, lon = location
    request_start = (timestamp - timedelta(days=1)).date().isoformat()
    request_end = (timestamp + timedelta(days=1)).date().isoformat()
    params = {
        "latitude": float(lat),
        "longitude": float(lon),
        "hourly": ",".join(OPEN_METEO_MARINE_HOURLY_VARIABLES),
        "start_date": request_start,
        "end_date": request_end,
        "timezone": "GMT",
        "cell_selection": "sea",
    }
    response = requests.get(
        OPEN_METEO_MARINE_API_URL,
        params=params,
        timeout=DEFAULT_TIDE_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    values = hourly.get("sea_level_height_msl") or []
    samples = []
    for time_value, level in zip(times, values):
        if level is None:
            continue
        samples.append((_parse_timestamp(f"{time_value}+00:00"), float(level)))
    if len(samples) < 2:
        raise ValueError("Open-Meteo response did not include enough sea-level samples.")
    samples.sort(key=lambda item: item[0])
    if timestamp < samples[0][0] or timestamp > samples[-1][0]:
        raise ValueError("Requested timestamp is outside the Open-Meteo response range.")

    sample_times = np.array([item[0].timestamp() for item in samples], dtype=np.float64)
    sample_levels = np.array([item[1] for item in samples], dtype=np.float64)
    tide_level = float(np.interp(timestamp.timestamp(), sample_times, sample_levels))

    def _interpolate_hourly(variable):
        variable_values = hourly.get(variable) or []
        variable_samples = []
        for time_value, value in zip(times, variable_values):
            if value is None:
                continue
            variable_samples.append((_parse_timestamp(f"{time_value}+00:00"), float(value)))
        if len(variable_samples) < 2:
            return None
        variable_samples.sort(key=lambda item: item[0])
        if timestamp < variable_samples[0][0] or timestamp > variable_samples[-1][0]:
            return None
        variable_times = np.array([item[0].timestamp() for item in variable_samples], dtype=np.float64)
        variable_data = np.array([item[1] for item in variable_samples], dtype=np.float64)
        return float(np.interp(timestamp.timestamp(), variable_times, variable_data))

    wave_height_m = _interpolate_hourly("wave_height")
    wave_period_s = _interpolate_hourly("wave_period")
    wave_direction_deg = _interpolate_hourly("wave_direction")
    wind_wave_height_m = _interpolate_hourly("wind_wave_height")
    swell_wave_height_m = _interpolate_hourly("swell_wave_height")
    ocean_current_velocity_kmh = _interpolate_hourly("ocean_current_velocity")

    sea_state_quality = "unknown"
    sea_state_warning = None
    if wave_height_m is not None:
        if wave_height_m >= 2.0:
            sea_state_quality = "rough"
            sea_state_warning = (
                "Wave height is high for shoreline extraction; foam/runup may reduce shoreline precision."
            )
        elif wave_height_m >= 1.0:
            sea_state_quality = "moderate"
            sea_state_warning = (
                "Moderate wave height may introduce runup/foam uncertainty in the extracted shoreline."
            )
        else:
            sea_state_quality = "calm"
    return {
        "tide_level": tide_level,
        "source": "open_meteo_marine",
        "source_quality": "medium",
        "reference_datum": "global_mean_sea_level",
        "fallback_used": False,
        "warning": (
            "Open-Meteo sea_level_height_msl includes tides and sea-level effects, "
            "but coastal accuracy is model-limited."
        ),
        "source_detail": "Open-Meteo Marine API sea_level_height_msl",
        "model_grid_latitude": payload.get("latitude"),
        "model_grid_longitude": payload.get("longitude"),
        "model_timezone": payload.get("timezone"),
        "wave_height_m": wave_height_m,
        "wave_period_s": wave_period_s,
        "wave_direction_deg": wave_direction_deg,
        "wind_wave_height_m": wind_wave_height_m,
        "swell_wave_height_m": swell_wave_height_m,
        "ocean_current_velocity_kmh": ocean_current_velocity_kmh,
        "sea_state_quality": sea_state_quality,
        "sea_state_warning": sea_state_warning,
    }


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
    except ImportError as exc:
        raise ImportError(
            "pyTMD is installed without the legacy prediction API expected by this pipeline, "
            "or a compatible pyTMD model setup is not available."
        ) from exc
    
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


def get_tide_range(location, method='auto'):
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


def validate_tide_data(timestamp, location, method='auto', expected_range=(-2, 5)):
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
        prediction = get_tide_prediction(timestamp, location, method=method)
        tide_level = float(prediction["tide_level"])
    except Exception as e:
        return {
            'valid': False,
            'tide_level': 0.0,
            'warning': f"Failed to compute tide level: {e}",
            'source': None,
            'source_quality': 'unavailable',
            'reference_datum': None,
            'fallback_used': True,
        }
    
    min_expected, max_expected = expected_range
    
    if tide_level < min_expected or tide_level > max_expected:
        return {
            'valid': False,
            'tide_level': tide_level,
            'warning': f"Tide level {tide_level:.2f}m outside expected range [{min_expected}, {max_expected}]",
            'source': prediction.get('source'),
            'source_quality': prediction.get('source_quality'),
            'reference_datum': prediction.get('reference_datum'),
            'fallback_used': prediction.get('fallback_used', False),
            'source_detail': prediction.get('source_detail'),
            'wave_height_m': prediction.get('wave_height_m'),
            'wave_period_s': prediction.get('wave_period_s'),
            'wave_direction_deg': prediction.get('wave_direction_deg'),
            'wind_wave_height_m': prediction.get('wind_wave_height_m'),
            'swell_wave_height_m': prediction.get('swell_wave_height_m'),
            'ocean_current_velocity_kmh': prediction.get('ocean_current_velocity_kmh'),
            'sea_state_quality': prediction.get('sea_state_quality'),
            'sea_state_warning': prediction.get('sea_state_warning'),
        }

    quality = prediction.get('source_quality', 'unknown')
    fallback_used = bool(prediction.get('fallback_used', False))
    warning = prediction.get('warning')
    valid = quality in ('high', 'medium') and not fallback_used
    if method == 'static':
        valid = True
    if not valid and warning is None:
        warning = f"Tide source quality is {quality}; not reliable enough for final datum correction."
    
    return {
        'valid': bool(valid),
        'tide_level': tide_level,
        'warning': warning,
        'source': prediction.get('source'),
        'source_quality': quality,
        'reference_datum': prediction.get('reference_datum'),
        'fallback_used': fallback_used,
        'source_detail': prediction.get('source_detail'),
        'requested_method': prediction.get('requested_method', method),
        'model_grid_latitude': prediction.get('model_grid_latitude'),
        'model_grid_longitude': prediction.get('model_grid_longitude'),
        'wave_height_m': prediction.get('wave_height_m'),
        'wave_period_s': prediction.get('wave_period_s'),
        'wave_direction_deg': prediction.get('wave_direction_deg'),
        'wind_wave_height_m': prediction.get('wind_wave_height_m'),
        'swell_wave_height_m': prediction.get('swell_wave_height_m'),
        'ocean_current_velocity_kmh': prediction.get('ocean_current_velocity_kmh'),
        'sea_state_quality': prediction.get('sea_state_quality'),
        'sea_state_warning': prediction.get('sea_state_warning'),
    }


def get_tide_uncertainty(location, method='auto'):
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
