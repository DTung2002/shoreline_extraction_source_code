# Validation input templates

These files are empty schemas, not measurements. Populate them only with
source-documented data before enabling the corresponding evidence gate.

## Independent surveyed shoreline

`independent_surveyed_shoreline.example.csv` requires a co-temporal RTK-GNSS,
UAV, LiDAR, or expert shoreline proxy with a stated CRS, shoreline definition,
horizontal uncertainty, acquisition time, and vertical datum.

## Co-registration controls

`coregistration_tie_points.example.csv` requires stable tie/control points
identified in both target and reference products. Report residuals in metres,
the accepted-point rule, CRS, and whether a correction was applied. ORB image
matches without surveyed/stable-point acceptance are only diagnostics.

## Local water levels and vertical datum

`local_water_level.example.csv` requires gauge observations or a documented
local datum transformation. The Sentinel-2 acquisition time, gauge station,
vertical datum, benchmark, uncertainty, and source must be retained.
