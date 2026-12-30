import json

from src.evaluation.external_baselines import benchmark_external_outputs


def _write_line(path, y):
    path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {},
                        "geometry": {"type": "LineString", "coordinates": [[0, y], [100, y]]},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def test_external_harness_scores_precomputed_output_with_common_metrics(tmp_path):
    truth = tmp_path / "truth.geojson"
    predicted = tmp_path / "predicted.geojson"
    _write_line(truth, 50)
    _write_line(predicted, 52)

    rows = benchmark_external_outputs(
        [
            {
                "scene_id": "case_A",
                "scene_path": "scene_A",
                "truth_geojson": str(truth),
                "predicted_geojson": str(predicted),
            }
        ],
        output_root=tmp_path / "out",
        commands={"CoastSat": None, "SAET": None},
        pixel_size_m=10.0,
        run_commands=False,
    )

    coast = next(row for row in rows if row["method"] == "CoastSat")
    assert coast["status"] == "SCORED"
    assert coast["MAE_m"] == 20.0
    assert coast["delta_K"] == 0
    assert coast["continuity_pct"] == 100.0


def test_temporal_reference_is_structural_only(tmp_path):
    reference = tmp_path / "reference.geojson"
    predicted = tmp_path / "predicted.geojson"
    _write_line(reference, 50)
    _write_line(predicted, 52)

    rows = benchmark_external_outputs(
        [
            {
                "scene_id": "case_structure",
                "scene_path": "",
                "truth_geojson": "",
                "reference_geojson": str(reference),
                "predicted_geojson": str(predicted),
            }
        ],
        output_root=tmp_path / "out",
        commands={"CoastSat": None},
        pixel_size_m=10.0,
        run_commands=False,
    )

    row = rows[0]
    assert row["status"] == "STRUCTURAL_SCORED_REFERENCE_ONLY"
    assert row["metric_scope"] == "temporal_reference_structure_only"
    assert row["delta_K"] == 0
    assert "MAE_m" not in row
