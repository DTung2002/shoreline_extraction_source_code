import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from src.postprocess.tidal_datum_correction import (
    apply_tidal_datum_correction,
    apply_tidal_level_normalization,
)


OUTPUT_ROOT = Path("data/output/tidal_test")


def _synthetic_dem(shape=(160, 240), zero_row=80.0, slope_per_row=0.08):
    dem = np.zeros(shape, dtype=np.float32)
    for row in range(shape[0]):
        dem[row, :] = (row - zero_row) * slope_per_row
    return dem


def _synthetic_shoreline(y=79.0, x_start=25.0, x_end=215.0, points=120):
    return [
        np.column_stack(
            [
                np.linspace(x_start, x_end, points, dtype=np.float32),
                np.full(points, y, dtype=np.float32),
            ]
        )
    ]


def _profile(pixel_size=10.0):
    return {
        "transform": type(
            "Transform",
            (),
            {"a": pixel_size, "b": 0.0, "d": 0.0, "e": -pixel_size},
        )(),
    }


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def _plot_case(path, original, normalized, datum_corrected):
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(12, 5), dpi=150)
    ax.plot(original[:, 0], original[:, 1], label="original shoreline", linewidth=2.0)
    ax.plot(normalized[:, 0], normalized[:, 1], label="reference -> target tide", linewidth=2.0)
    ax.plot(datum_corrected[:, 0], datum_corrected[:, 1], label="target -> datum", linewidth=2.0)
    ax.invert_yaxis()
    ax.set_title("Synthetic tidal shoreline correction")
    ax.set_xlabel("x (pixel)")
    ax.set_ylabel("y (pixel)")
    ax.legend()
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def run():
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

    dem = _synthetic_dem()
    profile = _profile()
    shoreline = _synthetic_shoreline()

    normalized = apply_tidal_level_normalization(
        shoreline,
        dem_data=dem,
        profile=profile,
        source_level_m=-0.3,
        target_level_m=0.6,
        normalization_stage="reference_to_target_tide",
        normalization_target_label="target scene water level",
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        slope_source="fixed",
        beach_slope_percent=2.25,
    )
    datum_corrected = apply_tidal_datum_correction(
        normalized["shorelines"],
        dem_data=dem,
        profile=profile,
        tide_level=0.6,
        target_datum_m=0.0,
        min_slope_percent=1.0,
        max_shift_m=250.0,
        max_reference_elevation_m=20.0,
        slope_source="fixed",
        beach_slope_percent=2.25,
    )

    report = {
        "case": "synthetic_tidal_correction",
        "reference_to_target_tide": normalized["metadata"],
        "target_to_common_datum": datum_corrected["metadata"],
        "artifacts": {
            "plot_png": str((OUTPUT_ROOT / "synthetic_tidal_correction.png").as_posix()),
            "report_json": str((OUTPUT_ROOT / "tidal_correction_report.json").as_posix()),
        },
    }

    _plot_case(
        OUTPUT_ROOT / "synthetic_tidal_correction.png",
        shoreline[0],
        normalized["shorelines"][0],
        datum_corrected["shorelines"][0],
    )
    _write_json(OUTPUT_ROOT / "tidal_correction_report.json", report)
    return report


def main():
    report = run()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
