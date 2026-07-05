Here is a high-level architectural view of the Python backend. To ensure we maintain the flexibility required to swap out alignment algorithms (like moving from DTW to Needleman-Wunsch later), I've structured the core logic using discrete processors and an alignment interface.

I recommend using **FastAPI** for this backend, as its native integration with Pydantic makes type-checking and API contract generation (OpenAPI/Swagger) effortless, which will speed up your React frontend development.

---

### 1. Core Domain Data Models (Pydantic / Dataclasses)

Before defining the classes, we need strict data structures to pass between them and eventually serve to the frontend for the piano roll visualizations.

Python

```
from pydantic import BaseModel
from typing import List, Optional, Tuple, Dict

class NoteEvent(BaseModel):
    note_id: str
    pitch: int
    onset: float  # in milliseconds or seconds
    duration: float
    velocity: int

class AlignedNote(NoteEvent):
    ref_note_index: Optional[int] = None
    expected_start_time: Optional[float] = None
    cluster_id: Optional[int] = None
    signed_timing_error: Optional[float] = None
    pitch_mismatch_error: Optional[float] = None
    duration_error: Optional[float] = None
    dynamic_jerkiness: Optional[float] = None
    tempo_evenness: Optional[float] = None
    error_cost: Optional[float] = None

class SegmentBoundary(BaseModel):
    reference_id: str
    start_time: float
    end_time: float
    confidence_score: float

```

---

### 2. Backend Classes & Methods

This structure separates MIDI parsing, the algorithmic heavy lifting, and the statistical aggregation.

#### `MidiProcessor`

Handles the ingestion and raw parsing of MIDI files (e.g., standardizing input from devices like a Yamaha Arius into a clean internal format).

Python

```
class MidiProcessor:
    def __init__(self, file_path: str):
        self.file_path = file_path

    def extract_notes(self) -> List[NoteEvent]:
        """Parses the MIDI file into a flat list of note events."""
        pass

    def generate_piano_roll_data(self, notes: List[NoteEvent]) -> Dict:
        """Formats note data specifically for frontend piano roll rendering."""
        pass

```

#### `SequenceAligner` (Base Class / Interface)

By abstracting the aligner, you can inject your current DTW implementation now and seamlessly introduce Needleman-Wunsch later.

Python

```
from abc import ABC, abstractmethod

class SequenceAligner(ABC):
    
    @abstractmethod
    def coarse_align(self, practice_notes: List[NoteEvent], reference_library: List['ReferencePiece']) -> List[SegmentBoundary]:
        """
        Convolves the first 50 notes of references against the practice sequence 
        using parallel threads. Returns identified time segments.
        """
        pass

    @abstractmethod
    def fine_align(self, practice_segment: List[NoteEvent], reference_notes: List[NoteEvent]) -> List[Tuple[int, int]]:
        """
        Performs the note-to-note mapping. 
        Returns a list of tuples: (practice_note_index, reference_note_index).
        """
        pass

```

#### `PerformanceAnalyzer`

The orchestrator. It takes the output of the aligner and calculates the analytical modes required by the PRD.

Python

```
class PerformanceAnalyzer:
    def __init__(self, aligner: SequenceAligner):
        self.aligner = aligner

    def calculate_note_metrics(self, practice_notes: List[NoteEvent], reference_notes: List[NoteEvent], alignment_map: List[Tuple[int, int]]) -> List[AlignedNote]:
        """
        Calculates cluster IDs, timing errors, pitch mismatches, velocity distributions, 
        and the composite 'error_cost' for each aligned note.
        """
        pass

    def aggregate_performance_stats(self, aligned_notes: List[AlignedNote]) -> Dict[str, float]:
        """
        Rolls up note-level metrics into high-level stats (e.g., overall accuracy %, 
        notes/s, average timing error) for the Library views.
        """
        pass

```

---

### 3. API Contract (RESTful JSON)

This contract defines how your React frontend will interact with the Python backend to populate the views defined in the PRD.

#### Practices

- `POST /api/practices/upload`
  - **Payload:** `multipart/form-data` (MIDI file).
  - **Action:** Triggers `MidiProcessor`, `coarse_align`, and initial DB insertion.
  - **Returns:** `202 Accepted` with a `practice_id` and an initial status (e.g., "processing").
- `GET /api/practices`
  - **Returns:** `200 OK`. A list of practice objects with high-level stats for the **Practice Library View**.
- `GET /api/practices/{practice_id}`
  - **Returns:** `200 OK`. Full details for the **Practice View**, including the raw list of `NoteEvent` objects (for the primary piano roll), audio file URL/path, and the list of detected `SegmentBoundary` objects.
- `POST /api/practices/{practice_id}/segments`
  - **Payload:** `{ "reference_id": "string", "start_time": float, "end_time": float }`
  - **Action:** Manually adds a segment (via the UI's piano roll highlighting feature) and triggers the `fine_align` pipeline for that specific chunk.
  - **Returns:** `200 OK` with updated segmentation data.
- `GET /api/practices/{practice_id}/performances/{reference_id}`
  - **Returns:** `200 OK`. Data for the **Performance View**. Contains the dual `AlignedNote` arrays (for the locked performance/reference piano rolls) heavily populated with all the analytical mode metadata (error costs, cluster IDs, etc.).

#### References

- `GET /api/references`
  - **Returns:** `200 OK`. A list of references with aggregated historical stats for the **Reference Library View**.
- `GET /api/references/{reference_id}`
  - **Returns:** `200 OK`. Data for the **Reference View**. Includes the reference `NoteEvent` array, historical average error per note (for the "Trouble Spots" mode), and timeseries data for the trend timeline graph.

---

PostgreSQL is the optimal choice here. Given the analytical nature of this application—specifically the need to calculate historical averages, standard deviations, and variances for the "Trouble Spots" mode—a robust relational database will allow you to push that computational heavy lifting down to the database layer rather than flooding Python’s memory.

Regarding pagination for the piano roll visualizations: this absolutely must be handled by the backend API. Sending 10,000+ `NoteEvent` objects to the React client in a single payload will cause the browser to choke.

For the library views, standard `limit`/`offset` pagination works. However, for the piano roll visualizations, you need **time-window pagination**. As the user pans or scrolls the piano roll in React, the frontend should request notes that fall within a specific time bracket (e.g., `start_time=0&end_time=30000` in ms).

Here is how the database layer should be structured to support this, using standard ORM concepts (like SQLAlchemy, which pairs perfectly with FastAPI).

### 1. Database Schema Models (ORM)

These models define the relational structure. `PerformanceNote` is where the volume will be highest, so it includes indexes on time and reference mapping.

Python

```
from datetime import datetime
from typing import List, Optional

class DBReferencePiece:
    id: str  # PK
    title: str
    composer: str
    notes: List['DBReferenceNote']  # One-to-Many

class DBPracticeSession:
    id: str  # PK
    date: datetime
    filename: str
    duration_ms: float
    segments: List['DBSegment']  # One-to-Many

class DBSegment:
    id: str  # PK
    practice_id: str  # FK
    reference_id: str  # FK
    start_time: float
    end_time: float
    performance_notes: List['DBPerformanceNote']  # One-to-Many

class DBReferenceNote:
    id: str  # PK
    reference_id: str  # FK
    note_index: int  # Order of the note in the piece
    pitch: int
    onset: float
    duration: float
    cluster_id: Optional[int]

class DBPerformanceNote:
    id: str  # PK
    segment_id: str  # FK
    pitch: int
    onset: float  # Indexed for time-window queries
    duration: float
    velocity: int
    
    # Analytical Metadata
    mapped_ref_note_index: Optional[int]  # FK to DBReferenceNote.note_index
    signed_timing_error: Optional[float]
    pitch_mismatch_error: Optional[float]
    error_cost: Optional[float]

```

### 2. Database Repository Layer (The API Contract Fulfiller)

The repository layer isolates the raw SQL/ORM queries from your routing logic. This is where we handle the pagination and the complex statistical aggregations.

Python

```
from typing import Dict, List, Tuple

class PracticeRepository:
    def __init__(self, db_session):
        self.db = db_session

    def get_paginated_practices(self, limit: int = 50, offset: int = 0) -> List[DBPracticeSession]:
        """Standard pagination for the Practice Library View."""
        pass

    def get_notes_in_time_window(self, segment_id: str, start_time_ms: float, end_time_ms: float) -> List[DBPerformanceNote]:
        """
        Time-window pagination for the Practice and Performance piano rolls.
        Triggered when the user pans/zooms in the React frontend.
        """
        # SQL equivalent: 
        # SELECT * FROM performance_notes 
        # WHERE segment_id = :id AND onset >= :start AND onset <= :end
        pass


class ReferenceRepository:
    def __init__(self, db_session):
        self.db = db_session

    def get_historical_note_averages(self, reference_id: str) -> List[Dict[str, float]]:
        """
        Powers the 'Trouble Spots' and Reference View piano roll.
        Calculates the mean and standard deviation of errors per note across ALL historical performances.
        """
        # SQL equivalent (PostgreSQL):
        # SELECT 
        #   mapped_ref_note_index, 
        #   AVG(error_cost) as mean_error, 
        #   STDDEV(error_cost) as variance_error,
        #   AVG(signed_timing_error) as avg_timing
        # FROM performance_notes pn
        # JOIN segments s ON pn.segment_id = s.id
        # WHERE s.reference_id = :reference_id
        # GROUP BY mapped_ref_note_index
        pass

    def get_trend_timeline_data(self, reference_id: str, mode: str) -> List[Tuple[datetime, float]]:
        """
        Powers the scatter plot/trend line beneath the Reference View.
        Returns the average error for a specific mode, grouped by practice date.
        """
        # SQL equivalent:
        # SELECT p.date, AVG(pn.signed_timing_error)
        # FROM practices p
        # JOIN segments s ON p.id = s.practice_id
        # JOIN performance_notes pn ON s.id = pn.segment_id
        # WHERE s.reference_id = :reference_id
        # GROUP BY p.date
        pass

```

### 3. API Updates for Time-Window Pagination

To support the React frontend querying chunks of the piano roll, the API contract outlined previously needs a slight adjustment to accept query parameters:

- `GET /api/practices/{practice_id}/segments/{segment_id}/notes`
  - **Query Params:** `?start_time=0&end_time=15000`
  - **Action:** Calls `PracticeRepository.get_notes_in_time_window()`.
  - **Returns:** A subset of `AlignedNote` objects. As the user pans to the right in the UI, React detects it is approaching the edge of the loaded data and fires a new request for `?start_time=15000&end_time=30000`.

### Database Design Notes for Scale

1. **Indexing is Critical:** Put B-Tree indexes on `segment_id` and `onset` in the `PerformanceNote` table. Your time-window queries will be instant.
2. **Materialized Views:** If the `get_historical_note_averages` query gets slow after you've uploaded hundreds of practices, PostgreSQL allows you to create a *Materialized View*. This pre-computes the averages and stores them like a static table, which you can refresh asynchronously when a new MIDI file finishes processing.

