from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_openapi_contract_exposes_key_endpoints_and_fields():
    app = create_app()
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()

    paths = spec["paths"]
    assert "/api/references" in paths
    assert "/api/references/{reference_id}" in paths
    assert "/api/practices/upload" in paths
    assert "/api/practices/{practice_id}/segments/{segment_id}/notes" in paths

    schemas = spec["components"]["schemas"]
    aligned_note_required = set(schemas["AlignedNote"]["required"])
    for field in ("note_id", "pitch", "onset", "duration", "velocity"):
        assert field in aligned_note_required

    ref_detail_props = schemas["ReferenceDetailResponse"]["properties"]
    assert "historical_note_averages" in ref_detail_props
    assert "trend_timeline" in ref_detail_props
    assert "performance_history" in ref_detail_props

    get_refs_params = paths["/api/references"]["get"]["parameters"]
    ref_param_names = {param["name"] for param in get_refs_params}
    assert {"limit", "offset"} <= ref_param_names

    get_ref_detail_params = paths["/api/references/{reference_id}"]["get"]["parameters"]
    detail_param_names = {param["name"] for param in get_ref_detail_params}
    assert {"reference_id", "trend_mode"} <= detail_param_names
