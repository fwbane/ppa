<!---
Copyright 2025 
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
    <p><b>Analyze piano practice sessions by comparing MIDI recordings against reference pieces using Dynamic Time Warping (DTW)</b></p>
</h3>

# 👋 Introduction

Piano Practice Analyzer (PPA) is a tool for analyzing piano practice sessions. It compares MIDI recordings of your practice against reference pieces from a library, identifying which pieces were played, detecting timing errors, missed notes, and additional notes. The system uses Dynamic Time Warping (DTW) algorithms to align performance notes with reference notes, providing detailed feedback on accuracy and timing deviations.

**Key Features:**
- Upload and analyze MIDI practice recordings
- Automatic detection of reference pieces within practice sessions
- Detailed note-by-note analysis with timing error detection
- Visual piano roll charts showing performance accuracy
- Practice history tracking and session management
- Reference library management for storing pieces to practice

**Use Cases:**
- Track progress on specific pieces over time
- Identify common timing errors and missed notes
- Analyze practice sessions to focus improvement efforts
- Compare multiple practice attempts of the same piece

# 🛠️ Installation

This project uses [uv](https://docs.astral.sh/uv/) for dependency and environment management. Please [install it](https://docs.astral.sh/uv/getting-started/installation/) before setting up the project.

## Prerequisites

- Python >= 3.10
- Node.js >= 18 (for frontend)
- uv package manager

## Setup

1. Clone the repository:
```bash
git clone <repository-url>
cd ppa
```

2. Install Python dependencies:
```bash
uv sync
```

3. Install frontend dependencies:
```bash
cd frontend
npm install
cd ..
```

## Database Setup

The application uses SQLite for data storage. The database will be automatically initialized on first run. Reference MIDI files should be placed in `data/reference/` and practice recordings in `data/performance/`.

# 🚀 How to run it

## 🔌 API Usage

The backend API is built with FastAPI and provides REST endpoints for session management, analysis, and reference library operations.

### Running the API Server

Start the API server:

```bash
python api_server.py
```

The API will be available at `http://localhost:5000`. API documentation is available at `http://localhost:5000/docs` (Swagger UI) or `http://localhost:5000/redoc`.

### Main API Endpoints

- `GET /api/sessions` - List all practice sessions
- `GET /api/v1/sessions/{session_id}` - Get detailed session analysis
- `POST /api/v1/sessions` - Upload and analyze a new MIDI practice session
- `POST /api/v1/sessions/{session_id}/spans/add` - Add a new span to a session
- `PUT /api/v1/sessions/{session_id}/spans` - Update session spans
- `GET /api/v1/references` - List all reference pieces
- `POST /api/v1/references` - Add a new reference MIDI file
- `POST /api/v1/references/scan-directory` - Scan directory for MIDI files
- `PUT /api/v1/references/{reference_id}` - Update reference metadata
- `GET /health` - Health check endpoint

### Docker Deployment

A `Dockerfile` is provided for containerized deployment. Build and run:

```bash
docker build -t piano-practice-analyzer .
docker run -p 5000:5000 piano-practice-analyzer
```

## 🎨 UI Usage

The frontend is a React application built with Vite, Material-UI, and Recharts for visualizations.

### Running the Frontend

Start the development server:

```bash
cd frontend
npm run dev
```

The UI will be available at `http://localhost:5173`.

### Building for Production

```bash
cd frontend
npm run build
```

The built files will be in `frontend/dist/`.

### Frontend Features

- **Home Page**: Upload practice sessions, view reference library, and browse practice history
- **Session Analysis View**: Interactive piano roll visualization with note-by-note analysis
- **Practice Tracking**: View detected pieces, timing errors, and performance metrics
- **Reference Management**: Add and manage reference pieces in the library

# 🚧 Limitations

- **MIDI Format Only**: The system currently only supports MIDI files (.mid, .midi). Audio recordings are not supported.

- **DTW Alignment Accuracy**: The Dynamic Time Warping algorithm may struggle with very different tempos or significant structural variations between performance and reference.

- **Single User**: The current implementation assumes a single user. Multi-user support would require authentication and user management features.

- **Reference Library Size**: Large reference libraries may slow down the initial scanning phase when analyzing new practice sessions.

- **Note Detection**: The system relies on MIDI note data. Very subtle timing nuances or dynamics may not be captured accurately depending on the MIDI recording quality.

# 👷 TODOs

- [ ] Add support for audio file analysis (convert to MIDI)
- [ ] Implement user authentication and multi-user support
- [ ] Add sheet music visualization with error highlighting
- [ ] Implement practice trend analysis and progress tracking
- [ ] Add export functionality for analysis reports
- [ ] Improve DTW algorithm performance for long pieces
- [ ] Add support for polyphonic error detection improvements
- [ ] Implement real-time MIDI input analysis
- [ ] Implement trill detection and handling
- [ ] Add multiple analysis modes (timing, dynamics, evenness/smoothness)
- [ ] Support audio playback in app
- [ ] Fix layout only taking up 1/3 of the screen lolz #BUG
- [x] Also the add span part is not working lololz #BUG
- [ ] Span table in database, class in backend code
- [ ] Replace all span tuples/lists etc. with span objects
- [ ] Bayesian optimization for best dtw loss values 
- [x] Add zoom and scroll to piano roll
"Togetherness": Notes that appear in a cluster, what is the average time distance between them, and variance?
"Accuracy": Just collapse into "note right or not"
Refine alignment: If reference note is missing, look before and after aligned notes of neighboring references for extra performance notes, if pitch is the same, add a link




# 📖 Citation

If you use this project in your research or work, please cite it appropriately:

```
@misc{piano-practice-analyzer,
      title={Piano Practice Analyzer: A DTW-based system for analyzing piano practice sessions}, 
      author={Fred Bane},
      year={2025},
      url={https://github.com/fwbane/ppa.git}
}
```

# 🤝 Contribute

Contributions are welcome! Please follow these guidelines:

- Install and use the dev-tools for correctly formatting the code when contributing to this repo
- Run `dev-tools/format.sh` (or `format.bat` on Windows) before submitting
- Run `dev-tools/lint.sh` (or `lint.bat` on Windows) to check for linting issues
- Follow the existing code style and conventions
- Write tests for new features
- Update documentation as needed

See [CONTRIBUTING.md](CONTRIBUTING.md) for more details.

## Development Tools

The project includes development tools for code formatting and linting:

- **Formatting**: Uses `ruff` for Python code formatting
- **Linting**: Uses `mypy` for type checking and `ruff` for linting
- **Frontend**: Uses ESLint for JavaScript/React code

Run the formatting and linting scripts from the project root:

```bash
# On Linux/Mac
./dev-tools/format.sh
./dev-tools/lint.sh

# On Windows
dev-tools\format.bat
dev-tools\lint.bat
```