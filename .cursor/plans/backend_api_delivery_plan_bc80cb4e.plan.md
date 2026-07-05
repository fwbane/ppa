---
name: Backend API Delivery Plan
overview: Implement a Python/FastAPI backend and API interface for MIDI ingestion, segmentation, alignment, analytics, and paginated piano-roll retrieval as defined by the PRD and architecture draft.
todos:
  - id: item-1-bootstrap
    content: Scaffold FastAPI backend runtime, config, and health endpoint.
    status: completed
  - id: item-2-schemas
    content: Implement Pydantic domain/API schemas for notes, segments, and analytics metadata.
    status: completed
  - id: item-3-db-schema
    content: Create SQLAlchemy models + initial PostgreSQL migration with required indexes.
    status: completed
  - id: item-4-midi
    content: Implement MIDI parsing and normalization service with robust error handling.
    status: completed
  - id: item-5-aligner
    content: Implement pluggable aligner abstraction and DTW coarse/fine baseline.
    status: completed
  - id: item-6-reference-ingest
    content: Implement API endpoints to upload a reference file or folder, parse/store reference notes, and persist coarse-align seed signatures.
    status: completed
  - id: item-7-metrics
    content: Implement per-note and aggregate performance analytics engine.
    status: completed
  - id: item-8-repositories
    content: Implement repository queries for pagination, time-window notes, and historical aggregates.
    status: completed
  - id: item-9-practice-api
    content: Implement practice-related API endpoints including upload, segmentation, performance detail, and notes window retrieval.
    status: completed
  - id: item-10-reference-api
    content: Implement reference list/detail API endpoints with trouble-spot and trend data.
    status: completed
  - id: item-11-hardening
    content: Add error mapping, logging/observability, contract tests, and performance smoke checks.
    status: completed
isProject: false
---

# Backend + API Implementation Plan

Sources used:
- [PRD](PRD.md)
- [Backend architecture](backend_architecture.md)

Key constraints carried into this plan:
- `SequenceAligner` must be an interface so DTW can be swapped later.
- API must support both library pagination (`limit`/`offset`) and piano-roll time-window pagination (`start_time`/`end_time`).
- Per-note analytical payload must include: `cluster_id`, `signed_timing_error`, `pitch_mismatch_error`, `duration_error`, `dynamic_jerkiness`, `tempo_evenness`, `error_cost`, `ref_note_index`, `expected_start_time`.
- Reference ingestion should persist a reusable coarse-align seed signature (first-N-note pitch representation) so coarse matching does not repeatedly recompute identical transforms.

```82:95:backend_architecture.md
class SequenceAligner(ABC):
    @abstractmethod
    def coarse_align(self, practice_notes, reference_library):
        ...

    @abstractmethod
    def fine_align(self, practice_segment, reference_notes):
        ...
```

```291:294:backend_architecture.md
- GET /api/practices/{practice_id}/segments/{segment_id}/notes
  - Query Params: ?start_time=0&end_time=15000
  - Returns: A subset of AlignedNote objects
```

## Work item 1: Bootstrap backend skeleton and runtime contracts
- **Scope**: Create a new backend service scaffold with FastAPI, dependency management, environment settings, app startup wiring, and health endpoint.
- **Primary files**:
  - [backend/app/main.py](backend/app/main.py)
  - [backend/app/core/config.py](backend/app/core/config.py)
  - [backend/pyproject.toml](backend/pyproject.toml)
  - [backend/tests/test_health.py](backend/tests/test_health.py)
- **Acceptance criteria**:
  - Service starts locally and exposes OpenAPI docs.
  - `GET /health` returns 200 with service/version metadata.
  - Configuration is environment-driven and validated at startup.
- **Tests**:
  - Unit test for settings validation defaults/overrides.
  - API test for `/health` success response and schema.

## Work item 2: Define domain schemas for notes, segments, and analytics payloads
- **Scope**: Implement Pydantic models mirroring the PRD and architecture entities (`NoteEvent`, `AlignedNote`, `SegmentBoundary`, list responses, detail responses).
- **Primary files**:
  - [backend/app/schemas/note.py](backend/app/schemas/note.py)
  - [backend/app/schemas/practice.py](backend/app/schemas/practice.py)
  - [backend/app/schemas/reference.py](backend/app/schemas/reference.py)
- **Acceptance criteria**:
  - All required analytical fields exist and are typed.
  - Request/response contracts for all planned endpoints are represented.
  - OpenAPI shows expected payload shapes for frontend integration.
- **Tests**:
  - Schema validation tests for required/optional fields.
  - Serialization tests for representative payload fixtures.

## Work item 3: Implement relational persistence schema and migrations
- **Scope**: Create PostgreSQL models and initial migration for practices, references, segments, reference notes, performance notes, and indexes for time-window queries.
- **Primary files**:
  - [backend/app/db/models.py](backend/app/db/models.py)
  - [backend/alembic/versions/0001_initial_schema.py](backend/alembic/versions/0001_initial_schema.py)
- **Acceptance criteria**:
  - Tables and foreign keys match architecture relationships.
  - Indexes exist for `segment_id` + `onset` on performance notes.
  - Migration can run up/down cleanly on an empty database.
- **Tests**:
  - Migration smoke test (upgrade then downgrade).
  - DB model tests for FK integrity and uniqueness constraints.

## Work item 4: Build MIDI ingestion and normalization pipeline
- **Scope**: Implement `MidiProcessor` for parsing MIDI into normalized note events and storing raw practice metadata.
- **Primary files**:
  - [backend/app/services/midi_processor.py](backend/app/services/midi_processor.py)
  - [backend/app/services/storage.py](backend/app/services/storage.py)
- **Acceptance criteria**:
  - Uploaded MIDI file produces deterministic ordered note events.
  - Onset, duration, pitch, velocity normalization rules are documented and applied.
  - Invalid/corrupt MIDI returns a clear 4xx error contract.
- **Tests**:
  - Unit tests with fixture MIDIs for single notes, chords, and tempo changes.
  - Negative tests for malformed files and unsupported content.

## Work item 5: Implement pluggable aligner abstraction + DTW baseline
- **Scope**: Add `SequenceAligner` interface, DTW implementation with local window sorting, and coarse segmentation matching against references.
- **Primary files**:
  - [backend/app/alignment/base.py](backend/app/alignment/base.py)
  - [backend/app/alignment/dtw_aligner.py](backend/app/alignment/dtw_aligner.py)
  - [backend/app/services/segmentation_service.py](backend/app/services/segmentation_service.py)
- **Acceptance criteria**:
  - Coarse alignment returns candidate `SegmentBoundary` objects with confidence.
  - Fine alignment returns note index mappings for a selected segment.
  - Aligner is dependency-injected so algorithm can be swapped without route changes.
- **Tests**:
  - Unit tests for coarse detection on known synthetic sequences.
  - Unit tests for fine alignment mapping on polyphonic/chord fixtures.
  - Contract test proving a mock aligner can replace DTW.

## Work item 6: Implement reference ingest endpoints (single file + folder) and coarse seed persistence
- **Scope**: Add APIs to upload a single reference MIDI or a folder/batch of reference MIDIs, parse + persist normalized reference notes, and store a reusable coarse-alignment seed signature for each reference.
- **Primary files**:
  - [backend/app/api/routes/references.py](backend/app/api/routes/references.py)
  - [backend/app/services/reference_ingestion_service.py](backend/app/services/reference_ingestion_service.py)
  - [backend/app/services/reference_seed_builder.py](backend/app/services/reference_seed_builder.py)
  - [backend/app/db/models.py](backend/app/db/models.py)
  - [backend/alembic/versions/0002_reference_seed_signature.py](backend/alembic/versions/0002_reference_seed_signature.py)
- **Acceptance criteria**:
  - Supports uploading one MIDI file and multiple files (folder/batch upload) via API with clear per-file success/failure reporting.
  - Each accepted reference persists canonical note events and a deterministic first-50-note coarse seed signature.
  - Duplicate detection and idempotency rules are defined (e.g., filename+hash or explicit reference key) so re-uploads do not create silent duplicates.
  - Invalid files return stable 4xx error payloads without aborting successful files in the same batch.
- **Tests**:
  - API tests for single-file and multi-file upload flows (happy path + mixed valid/invalid batch).
  - Service tests for deterministic seed generation and duplicate handling.
  - Migration test confirming seed-signature column/index exists and downgrades cleanly.

## Work item 7: Implement performance metric computation engine
- **Scope**: Build `PerformanceAnalyzer` to compute per-note metrics and aggregate session/reference stats.
- **Primary files**:
  - [backend/app/services/performance_analyzer.py](backend/app/services/performance_analyzer.py)
  - [backend/app/services/metrics.py](backend/app/services/metrics.py)
- **Acceptance criteria**:
  - Computes each required per-note metric, including timing, pitch mismatch, duration error, dynamic jerkiness, tempo evenness, and composite `error_cost`.
  - Supports togetherness cluster tagging for notes within `<50ms` windows.
  - Produces aggregate stats for practice and reference library views.
- **Tests**:
  - Deterministic unit tests for each metric function with numeric assertions.
  - Property-style tests for metric stability under uniform tempo scaling.
  - Regression fixtures for cluster detection edge cases around 50ms boundaries.

## Work item 8: Implement repositories for pagination and historical aggregates
- **Scope**: Add repository layer for library pagination, time-window note retrieval, historical per-note averages, and trend timeline series.
- **Primary files**:
  - [backend/app/repositories/practice_repository.py](backend/app/repositories/practice_repository.py)
  - [backend/app/repositories/reference_repository.py](backend/app/repositories/reference_repository.py)
- **Acceptance criteria**:
  - `limit`/`offset` pagination works for practice/reference list views.
  - Time-window query returns only notes inside requested bounds and stable ordering.
  - Historical aggregate queries return mean/stddev and date-grouped trend data.
- **Tests**:
  - Repository integration tests with seeded DB fixtures.
  - Query correctness tests for boundary-inclusive/exclusive time windows.
  - Performance test target for time-window query latency on large note sets.

## Work item 9: Expose core REST endpoints for practices flow
- **Scope**: Implement routes: upload, list practices, practice detail, add manual segment, performance detail per reference, and segment notes window endpoint.
- **Primary files**:
  - [backend/app/api/routes/practices.py](backend/app/api/routes/practices.py)
  - [backend/app/api/dependencies.py](backend/app/api/dependencies.py)
- **Acceptance criteria**:
  - Endpoints and status codes match architecture (`202` for upload processing, `200` for retrievals).
  - Manual segment endpoint triggers fine alignment + metric recomputation for that segment.
  - Responses are schema-compliant and include frontend-required fields.
- **Tests**:
  - API integration tests per endpoint (happy path + validation failures).
  - End-to-end test from upload to retrieved practice detail with segments.

## Work item 10: Expose reference library and deep-dive endpoints
- **Scope**: Implement routes for reference list and reference detail with aggregated note-level history + trend timeline.
- **Primary files**:
  - [backend/app/api/routes/references.py](backend/app/api/routes/references.py)
- **Acceptance criteria**:
  - `GET /api/references` returns reference library stats.
  - `GET /api/references/{reference_id}` returns note-level historical averages and trend series required by reference view.
  - Trouble-spot data can be derived directly from API response without additional backend roundtrips.
- **Tests**:
  - API tests for list/detail schemas and pagination behavior.
  - Aggregation correctness tests against seeded multi-practice datasets.

## Work item 11: Operational hardening, observability, and API readiness checks
- **Scope**: Add error handling, structured logging, basic metrics, and contract/performance gates for frontend handoff.
- **Primary files**:
  - [backend/app/core/errors.py](backend/app/core/errors.py)
  - [backend/app/core/logging.py](backend/app/core/logging.py)
  - [backend/tests/contract/test_openapi_contract.py](backend/tests/contract/test_openapi_contract.py)
- **Acceptance criteria**:
  - Domain errors map to stable API error responses.
  - Request tracing/logging is enabled for upload and analysis pipelines.
  - OpenAPI contract and key performance checks pass in CI.
- **Tests**:
  - Error mapping tests (validation, not-found, processing failures).
  - OpenAPI snapshot/contract test for frontend API stability.
  - Load-smoke tests for upload + notes window retrieval endpoints.

## Delivery sequence and dependency flow

```mermaid
flowchart TD
  item1[Item1_Scaffold] --> item2[Item2_Schemas]
  item2 --> item3[Item3_DBModels]
  item2 --> item4[Item4_MidiIngestion]
  item4 --> item6[Item6_ReferenceIngest]
  item3 --> item8[Item8_Repositories]
  item6 --> item8
  item4 --> item5[Item5_Aligner]
  item5 --> item7[Item7_Metrics]
  item7 --> item9[Item9_PracticeAPI]
  item8 --> item9
  item8 --> item10[Item10_ReferenceAPI]
  item9 --> item11[Item11_Hardening]
  item10 --> item11
```

Implementation note: each work item is independently deliverable and reviewable, but Items 9-10 depend on upstream schema/repository/services being complete.