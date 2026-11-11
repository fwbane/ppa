from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.note import AlignedNote
from app.schemas.practice import (
    AddSegmentRequest,
    PerformanceDetailResponse,
    PracticeDetailResponse,
)
from app.schemas.reference import (
    HistoricalNoteAverage,
    ReferenceDetailResponse,
    ReferenceListResponse,
    ReferenceSummary,
    TrendTimelinePoint,
)


def test_aligned_note_accepts_all_required_analytics_fields():
    aligned = AlignedNote(
        note_id="n-1",
        pitch=64,
        onset=120.0,
        duration=240.0,
        velocity=92,
        cluster_id=3,
        signed_timing_error=-12.5,
        pitch_mismatch_error=0.0,
        duration_error=4.2,
        dynamic_jerkiness=0.3,
        tempo_evenness=0.92,
        error_cost=0.18,
        ref_note_index=11,
        expected_start_time=132.5,
    )

    assert aligned.cluster_id == 3
    assert aligned.signed_timing_error == -12.5
    assert aligned.pitch_mismatch_error == 0.0
    assert aligned.duration_error == 4.2
    assert aligned.dynamic_jerkiness == 0.3
    assert aligned.tempo_evenness == 0.92
    assert aligned.error_cost == 0.18
    assert aligned.ref_note_index == 11
    assert aligned.expected_start_time == 132.5


def test_add_segment_request_validates_time_bounds():
    with pytest.raises(ValidationError):
        AddSegmentRequest(reference_id="ref-a", start_time=800.0, end_time=800.0)

    valid = AddSegmentRequest(reference_id="ref-a", start_time=100.0, end_time=450.0)
    assert valid.end_time > valid.start_time


def test_practice_detail_and_performance_payloads_serialize_fixture():
    practice_detail = PracticeDetailResponse.model_validate(
        {
            "practice_id": "p-123",
            "performed_at": "2026-05-25T12:00:00Z",
            "filename": "session.mid",
            "duration_ms": 30250.0,
            "notes": [
                {
                    "note_id": "n-1",
                    "pitch": 60,
                    "onset": 0.0,
                    "duration": 500.0,
                    "velocity": 90,
                }
            ],
            "segments": [
                {
                    "segment_id": "s-1",
                    "reference_id": "ref-1",
                    "start_time": 0.0,
                    "end_time": 5000.0,
                    "confidence_score": 0.95,
                }
            ],
        }
    )

    performance = PerformanceDetailResponse(
        practice_id="p-123",
        practice_filename="practice.mid",
        reference_id="ref-1",
        reference_title="Piece",
        performance_notes=[
            AlignedNote(
                note_id="n-1",
                pitch=60,
                onset=0.0,
                duration=500.0,
                velocity=90,
                error_cost=0.02,
            )
        ],
        reference_notes=[
            AlignedNote(
                note_id="r-1",
                pitch=60,
                onset=0.0,
                duration=500.0,
                velocity=88,
                ref_note_index=0,
            )
        ],
        aggregate_stats={"accuracy_percent": 99.5},
    )

    assert practice_detail.model_dump()["practice_id"] == "p-123"
    assert performance.model_dump()["aggregate_stats"]["accuracy_percent"] == 99.5


def test_reference_detail_serialization_fixture():
    ref_detail = ReferenceDetailResponse(
        reference_id="ref-42",
        title="Etude in C",
        composer="Composer Name",
        notes=[
            {
                "note_id": "r-1",
                "pitch": 60,
                "onset": 0.0,
                "duration": 250.0,
                "velocity": 70,
            }
        ],
        historical_note_averages=[
            HistoricalNoteAverage(
                ref_note_index=0,
                mean_error=0.12,
                stddev_error=0.05,
                avg_timing_error=3.0,
                avg_togetherness=0.84,
                avg_jerkiness=0.09,
                avg_tempo_evenness=0.91,
                avg_accuracy=0.98,
            )
        ],
        trend_timeline=[
            TrendTimelinePoint(
                timestamp=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
                value=0.12,
            )
        ],
        performance_history=[
            {
                "practice_id": "p-123",
                "segment_id": "s-1",
                "performed_at": "2026-05-25T12:00:00Z",
                "note_count": 42,
                "accuracy_percent": 98.3,
                "average_error_cost": 0.11,
                "avg_dynamic_jerkiness": 0.08,
            }
        ],
    )

    payload = ref_detail.model_dump(mode="json")
    assert payload["reference_id"] == "ref-42"
    assert payload["trend_timeline"][0]["timestamp"] == "2026-05-25T12:00:00Z"
    assert payload["historical_note_averages"][0]["avg_togetherness"] == 0.84
    assert payload["historical_note_averages"][0]["avg_jerkiness"] == 0.09
    assert payload["historical_note_averages"][0]["avg_tempo_evenness"] == 0.91
    assert payload["historical_note_averages"][0]["avg_accuracy"] == 0.98
    assert payload["performance_history"][0]["segment_id"] == "s-1"
    assert payload["performance_history"][0]["note_count"] == 42
    assert payload["performance_history"][0]["avg_dynamic_jerkiness"] == 0.08


def test_reference_summary_and_list_serialization_fixture():
    summary = ReferenceSummary(
        reference_id="ref-1",
        title="Moonlight Sonata",
        composer="L. van Beethoven",
        times_performed=17,
        accuracy_percent=97.4,
        notes_per_second=6.2,
        alignment_cost=0.22,
        avg_timing_error_ms=8.4,
        avg_togetherness=0.88,
        filename="moonlight.mid",
    )
    response = ReferenceListResponse(
        items=[summary],
        limit=25,
        offset=0,
        total=1,
    )

    payload = response.model_dump(mode="json")
    assert payload["items"][0]["reference_id"] == "ref-1"
    assert payload["items"][0]["times_performed"] == 17
    assert payload["items"][0]["notes_per_second"] == 6.2
    assert payload["items"][0]["alignment_cost"] == 0.22
    assert payload["items"][0]["avg_timing_error_ms"] == 8.4
    assert payload["items"][0]["avg_togetherness"] == 0.88
