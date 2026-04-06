"""Visualization endpoints."""

from fastapi import APIRouter, Query

from ..visualization import VisualizationResponse, VisualizationType
from .dependencies import visualization_service

router = APIRouter(tags=["visualizations"])


@router.get(
    "/api/sessions/{session_id}/performances/{performance_id}/visualization",
    response_model=VisualizationResponse,
)
async def get_performance_visualization(
    session_id: int,
    performance_id: int,
    viz_type: VisualizationType = Query(default=VisualizationType.TIMING, alias="type"),
) -> VisualizationResponse:
    return visualization_service.build_performance_visualization(
        session_id=session_id,
        performance_id=performance_id,
        visualization_type=viz_type,
    )


@router.get(
    "/api/v1/references/{reference_id}/visualization",
    response_model=VisualizationResponse,
)
async def get_reference_visualization(
    reference_id: int,
    viz_type: VisualizationType = Query(default=VisualizationType.TIMING, alias="type"),
) -> VisualizationResponse:
    return visualization_service.build_reference_visualization(
        reference_id=reference_id,
        visualization_type=viz_type,
    )
