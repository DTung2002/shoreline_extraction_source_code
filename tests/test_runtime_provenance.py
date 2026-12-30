import numpy as np
from affine import Affine

from scripts.build_runtime_provenance_audit import _guide_decision_rows
from src.water_detection.orchestrator import _bridge_shorelines_with_guide


def test_runtime_bridge_emits_a_decision_event():
    target = [
        np.asarray([[2.0, 5.0], [4.0, 5.0]], dtype=np.float32),
        np.asarray([[6.0, 5.0], [8.0, 5.0]], dtype=np.float32),
    ]
    guide = [np.asarray([[2.0, 5.0], [8.0, 5.0]], dtype=np.float32)]
    result = _bridge_shorelines_with_guide(
        target,
        guide,
        cloud_mask=np.ones((20, 20), dtype=bool),
        profile={"transform": Affine(10.0, 0.0, 0.0, 0.0, -10.0, 0.0)},
        max_endpoint_distance_m=100.0,
        max_bridge_length_m=100.0,
        min_cloud_bridge_ratio=0.1,
    )

    assert result["metadata"]["merged_pairs"] == 1
    assert result["metadata"]["bridge_events"][0]["decision"] == "ACCEPTED_GUIDE_BRIDGE"


def test_guide_decision_rows_flatten_nested_event_fields():
    rows = _guide_decision_rows(
        "A",
        {
            "gap_decisions": [
                {
                    "event_id": "supplement_001",
                    "stage": "REFERENCE_SUPPLEMENT_FILTER",
                    "decision": "ACCEPTED_REFERENCE_SUPPLEMENT",
                    "criteria": {"min_points": 24},
                }
            ]
        },
        guide_only=True,
    )

    assert rows[0]["case_id"] == "A"
    assert rows[0]["criteria"] == '{"min_points":24}'
    assert rows[0]["source_status"] == "RUNTIME_GUIDE_REPLAY_FROM_ARCHIVED_RASTERS"
