<!---
Copyright 2025-2026
-->

<h1 align="center">🎹 Piano Practice Analyzer</h1>

<p align="center">
    <a href="LICENSE">
        <img alt="license" src="https://img.shields.io/badge/license-CC_BY_NC_ND_4.0-green">
    </a>
    <a href="CODE_OF_CONDUCT.md">
        <img alt="Contributor Covenant" src="https://img.shields.io/badge/Contributor%20Covenant-v2.0-green">
    </a>
</p>

<h3 align="center">
    <p><b>Analyze piano practice sessions by comparing MIDI recordings against a reference library</b></p>
</h3>

# 👋 Introduction

Piano Practice Analyzer (PPA) is a tool for analyzing piano practice sessions. It compares MIDI recordings of your practice against reference pieces from a library, identifying which pieces were played, detecting timing errors, missed notes, and extra notes, and giving detailed feedback on accuracy and timing deviations.

**Key Features:**
- Upload and analyze MIDI practice recordings
- Automatic detection of reference pieces within a practice session, including repeated/partial takes
- Detailed note-by-note analysis: timing error, pitch mismatch, duration error, dynamic and tempo evenness, togetherness and the gap between the hands (see "What the metrics mean")
- Interactive piano roll visualizations with several analytical color modes (timing, pitch, velocity, dynamics, tempo evenness, togetherness, duration)
- Manual segment editing: add, adjust, or delete a detected match
- Reference library management with per-piece historical trends and "trouble spots"

**Use Cases:**
- Track progress on specific pieces over time
- Identify common timing errors and missed notes
- Analyze practice sessions to focus improvement efforts
- Compare multiple practice attempts of the same piece, including separate takes within one session

# 🏗 Architecture

The repository is split into two independent projects:

```
backend/    FastAPI + SQLAlchemy service (Python) — see backend_architecture.md
frontend/   React + Vite single-page app (JavaScript)
data/       Sample scores/ (MusicXML), reference/ and performance/ (MIDI) for local testing
```


### What the metrics mean

Each is measured against your own playing, not against a metronome or another pianist, and is left blank where there is nothing to compare a note with.

- **Timing error** (ms): distance from a smooth tempo curve through your surrounding notes. Rubato and stops are reported separately.
- **Tempo evenness**: how close the step into each note is to the length your local tempo calls for; 0.9 means steps are typically 10% too short (hurried) or too long (dragged).
- **Dynamic evenness** (MIDI velocity): how much louder or softer a note is than the surrounding notes of the same voice.
- **Togetherness**: 1 when notes written together are struck at the same instant, 0 at 50 ms or more from the chord's average. Rolled chords and single lines are not scored.
- **Gap between hands** (ms): the typical distance between the hands where both play, and which one tends to come later. Needs a score with two staves, or a hands-together scale or arpeggio.

## Backend

The backend ingests MIDI files, aligns a practice recording against the reference library, and serves per-note analytics over a REST API. The alignment pipeline (`backend/app/alignment/`) is:

1. **Chord-set grouping** (`chord_grouping.py`) — group near-simultaneous notes into chord events, with different grouping strategies for the clean/quantized reference data vs. a human performance (which can roll a chord arbitrarily, or play a fast run that must *not* be mistaken for a chord).
2. **Affine-gap chord alignment** (`chord_alignment.py`, Gotoh-style, Jaccard pitch-set distance) — two variants over the same DP, used at different stages. `coarse_align` uses Smith–Waterman-style **local** alignment (`local_align`) with free start/end on both sides, to find *where* (and whether) a reference occurs at all within a practice session, including restarting past a bad patch to find repeated/distinct occurrences. Once a segment is known to match a given reference, `fine_align` re-scores it with **glocal** alignment (`glocal_align`): the reference is spanned start-to-end while the performance side keeps free endpoints, so a bad patch in the middle (e.g. a trill) costs one bounded affine gap instead of giving local alignment's "restart from zero" an excuse to silently truncate the rest of a genuinely matching performance.
3. **Windowed note assignment** (`note_assignment.py`) — resolves final note-to-note pairs via the Hungarian algorithm (`scipy.optimize.linear_sum_assignment`) over a small time window around each mapped chord, correctly handling rolled-vs-block chords, swapped note order, and one-wrong-note-in-a-chord without forcing an implausible pairing.

This replaced an earlier raw-pitch DTW approach that struggled with chord asynchrony and boundary notes (see git history on this branch for the full before/after).

## Frontend

The React app is largely the same UI that existed before the backend rewrite, adapted to the new API contract and data model:
- A single API client (`frontend/src/api/client.js`) — every backend call goes through here.
- Per-note analytical coloring now happens **client-side** (`frontend/src/colorModes.js`) against raw error metrics, rather than the backend pre-rendering colors.
- Performances are addressed by segment (`segment_id`), not by array index, so two takes of the same reference in one session are tracked and scored independently.

# 🛠️ Installation

## Prerequisites

- Python >= 3.10
- Node.js >= 18
- [uv](https://docs.astral.sh/uv/) (recommended for the backend; plain `pip` also works against `backend/pyproject.toml`)

## Backend setup

```bash
cd backend
uv sync --extra dev          # or: pip install -e ".[dev]"
uv run alembic upgrade head  # creates/updates backend.db (SQLite)
```

## Frontend setup

```bash
cd frontend
npm install
```

## Sample data

`data/scores/` holds MusicXML scores (all of WTC Book 1's preludes, three from Book 2, Invention 8; origins and licences in its `SOURCES.md`), `data/reference/` holds MIDI references for scales, arpeggios and the Beethoven variations, and `data/performance/` holds real practice takes. They are useful for exercising the pipeline locally without your own recordings.

# 🚀 How to run it

## Backend

From `backend/`:

```bash
uv run uvicorn app.main:app --reload --port 8000
```

The API is available at `http://localhost:8000`, with interactive docs at `http://localhost:8000/docs` (Swagger UI) or `/redoc`. Health check: `GET /health`.

### Main API endpoints

- `GET /api/practices` — list practice sessions
- `POST /api/practices/upload` — upload a practice MIDI file; triggers automatic segmentation against the reference library
- `GET /api/practices/{practice_id}` — practice detail (raw notes + detected segments)
- `DELETE /api/practices/{practice_id}` — delete a practice and recompute aggregate stats for any references it touched
- `POST /api/practices/{practice_id}/segments` — manually add a segment
- `PUT /api/practices/{practice_id}/segments/{segment_id}` — update one segment's reference/time range and re-run alignment for it
- `DELETE /api/practices/{practice_id}/segments/{segment_id}` — remove a segment
- `GET /api/practices/{practice_id}/segments/{segment_id}/performance` — single-take aligned note detail + aggregate stats
- `GET /api/practices/{practice_id}/performances/{reference_id}` — combined view pooling every segment of a reference within a practice
- `GET /api/practices/{practice_id}/segments/{segment_id}/notes` — time-windowed aligned notes (for piano-roll pagination)
- `GET /api/references` — list reference pieces (always includes aggregate historical stats)
- `POST /api/references/upload` / `POST /api/references/upload-batch` — add one or many reference MIDI files
- `GET /api/references/{reference_id}` — reference detail, including historical note averages, trend timeline, and per-practice history
- `PUT /api/references/{reference_id}` — update a reference's title/composer

### Environment configuration

Settings are read from environment variables with a `BACKEND_` prefix (see `backend/app/core/config.py`), or from a `backend/.env` file:

- `BACKEND_DATABASE_URL` — SQLAlchemy database URL (default: `backend/backend.db`, resolved to an absolute path so it's independent of your working directory)
- `BACKEND_CORS_ORIGINS` — comma-separated allowed CORS origins (default: `http://localhost:5173,http://localhost:3000`)
- `BACKEND_API_PREFIX` — API route prefix (default: `/api`)
- `BACKEND_ENVIRONMENT` — `local` | `dev` | `staging` | `prod` (default: `local`)
- `BACKEND_DEBUG` — verbose logging (default: `false`)

## Frontend

```bash
cd frontend
npm run dev
```

The UI is available at `http://localhost:5173` and proxies `/api` to `http://localhost:8000` (see `frontend/vite.config.js`) — start the backend first.

### Building for production

```bash
cd frontend
npm run build   # output in frontend/dist/
```

### Frontend features

- **Home Page**: upload a practice recording, browse the reference library and practice history
- **Practice Library Page**: sortable table of every practice session (date, duration, note count, references detected, aggregate accuracy/timing/togetherness), jump into a session or delete it
- **Session Page**: full-session piano roll, detected/added segments (one row per take, editable start/end times, delete), add a missed match manually
- **Performance Detail Page**: dual reference/performance piano roll colored by analytical mode, per-metric stats and histograms, one page per take
- **Reference Library Page**: inline metadata editing, single-file and multi-file upload
- **Reference Details Page**: aggregated "trouble spots" piano roll across all historical performances, plus a practice-history trend chart

# 🧪 Testing

Backend:

```bash
cd backend
uv run pytest
```

Frontend:

```bash
cd frontend
npm run lint
npm run test:ci   # one pre-existing suite fails in this environment -- see Limitations
```

There's also a real-data smoke script (`backend/scripts/alignment_real_data_smoke.py`) that uploads a folder of reference files plus a practice file against a running backend and sanity-checks the full pipeline end to end — useful after touching the alignment code.

`backend/scripts/` also has a few one-off maintenance scripts, run as `python scripts/<name>.py` from `backend/`:

- `ingest_practices_from_directory.py` — bulk-ingest every MIDI file in a directory (default: `data/performance`) as a practice session, reusing the same upload pipeline as the API; skips files already ingested and empty recordings, and needs the references uploaded first
- `backfill_practice_aggregate_stats.py`, `backfill_reference_aggregate_stats.py`, `backfill_segment_aggregate_stats.py` — recompute the precomputed `aggregate_stats` JSON columns for existing rows after the `AggregateStats` shape changes
- `backfill_performed_at_from_filename.py`, `backfill_signed_pitch_mismatch.py` — re-derive specific fields on existing rows after a one-time change in how that field is computed

# 🚧 Limitations

- **MIDI format only** — audio recordings are not supported.
- **Alignment thresholds are untuned** — the chord grouping windows and affine-gap alignment thresholds (`backend/app/alignment/`) are reasonable starting points, not measured against a large corpus of real practice data. Expect to retune them.
- **Trills can still tank coarse-align confidence** — fast alternating-note passages get grouped into chords by timing alone, which can't tell a trill/tremolo apart from a genuine rolled chord. `fine_align` no longer truncates a match because of this (it uses a "glocal" alignment — free series endpoints, but the reference is always fully spanned — so a bad patch costs a bounded gap instead of an excuse to give up on everything after it), but `coarse_align`'s "is this reference present at all" scoring still uses local alignment and can badly underscore a genuine match. Root-caused; see [`trill_alignment_investigation.md`](trill_alignment_investigation.md) for the original writeup and [`coarse_align_glocal_rescore_plan.md`](coarse_align_glocal_rescore_plan.md) for the validated-but-not-yet-implemented coarse-align fix.
- **Practice analysis is slow** — uploading a practice can take several minutes, dominated by `coarse_align` scanning every reference in the library against the full practice (`backend/app/alignment/dtw_aligner.py`). See [`coarse_align_seed_prefilter_plan.md`](coarse_align_seed_prefilter_plan.md) for a proposed fix (not yet implemented).
- **Audio playback is stubbed** — the player UI exists but isn't wired to a real audio source; MIDI files aren't natively audio, and this hasn't been prioritized yet.
- **Single user** — no authentication or multi-user support.
- **Frontend test coverage gap** — `PianoRollPlot`-dependent component tests can't run under the current `vitest`/`jsdom` setup without the `canvas` package and additional polyfills (`URL.createObjectURL`, etc.); this predates the rewrite and hasn't been fixed. Non-DOM logic (e.g. `colorModes.js`) has real unit test coverage.
- **`dev-tools/` scripts predate this rewrite** — `dev-tools/format.sh` and `lint.sh` still target a top-level `src/` layout and `ruff`/`mypy` dependencies from before the backend moved to `backend/app/`; neither tool is currently part of `backend/pyproject.toml`. Use `uv run pytest` from `backend/` for now until those scripts (and dev dependencies) are updated.

# 👷 Roadmap

- [ ] Retune alignment thresholds against a larger corpus of real practice recordings
- [ ] Real audio playback (or in-browser MIDI synthesis) in the Performance/Session views
- [ ] Sheet music visualization with error highlighting
- [ ] Export functionality for analysis reports
- [ ] User authentication and multi-user support
- [ ] Fix trill/repeated-note misalignment dragging down `coarse_align` confidence — see [`coarse_align_glocal_rescore_plan.md`](coarse_align_glocal_rescore_plan.md) for the validated fix (the `fine_align` half of this is already done)
- [ ] Speed up practice upload/analysis with a raw-pitch seed prefilter — see [`coarse_align_seed_prefilter_plan.md`](coarse_align_seed_prefilter_plan.md); moving analysis to a background task instead of blocking the upload request is also worth considering independently
- [ ] Restore `ruff`/`mypy` dev tooling and update `dev-tools/` scripts for the `backend/app/` layout

# 📖 Citation

If you use this project in your research or work, please cite it appropriately:

```
@misc{piano-practice-analyzer,
      title={Piano Practice Analyzer: A chord-aware sequence alignment system for analyzing piano practice sessions},
      author={Fred Bane},
      year={2025},
      url={https://github.com/fwbane/ppa.git}
}
```

# 🤝 Contribute

Contributions are welcome! Please:

- Follow the existing code style and conventions in `backend/app/` and `frontend/src/`
- Run `uv run pytest` (backend) and `npm run lint && npm run test:ci` (frontend) before submitting
- Write tests for new features
- Update documentation as needed

See [CONTRIBUTING.md](CONTRIBUTING.md) for more details.
