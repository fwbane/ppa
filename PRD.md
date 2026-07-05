Here is a draft of the Product Requirements Document (PRD) based on your specifications. I have structured it to be clear and actionable for development, and I’ve included some preliminary mathematical definitions for your analytical modes to help solidify the backend logic.

---

# Product Requirements Document: Piano Practice Analysis Platform

## 1. Product Overview

**Objective:** To develop a web application that serves as a comprehensive library and analytical tool for piano practices. The platform ingests MIDI files from digital pianos, segments them against a library of reference pieces, and provides granular, note-level performance analysis through interactive piano roll visualizations.

**Tech Stack Requirements:**

- **Backend:** Python (Handling MIDI parsing, DTW sequence alignment, and statistical aggregation).
- **Frontend:** React (Utilizing robust charting libraries like Plotly for the highly interactive, synchronized pan/zoom/scroll piano roll views).

---

## 2. User Interface & Views

### 2.1 Top-Level Navigation


|                       |                                                         |                                                                                                                                                             |
| --------------------- | ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **View**              | **Description**                                         | **Key Data / Actions**                                                                                                                                      |
| **Home**              | Dashboard overview of reference and practice libraries. | - Upload box for MIDI files. - Trigger backend analysis/segmentation pipeline. - High-level summary tables.                                             |
| **Reference Library** | Aggregated list of all reference pieces.                | `Title`, `Composer`, `Accuracy (%)`, `Notes/s`, `Alignment Cost`, `Avg Timing Err (ms)`, `Avg Togetherness Score`, `Times Performed`, `Filename`.           |
| **Practice Library**  | Log of all user performances.                           | `Date`, `Detected References (Count)`, `Duration`, `Notes (Count)`, `Accuracy (%)`, `Notes/s`, `Alignment Cost`, `Avg Timing Err (ms)`, `Avg Togetherness`. |


### 2.2 Deep Dive Views

- **Practice View:**
  - **Audio/Playback:** Web audio player for the performance.
  - **Timeline:** Visual bar showing segmented reference matches. Hover states reveal match details.
  - **Piano Roll:** Interactive, scrollable/pannable piano roll of the full session.
  - **Segmentation Controls:** Ability to manually add/highlight a segment on the piano roll, prefilling start/stop times. User selects the reference, confirming to trigger the fine-grained alignment pipeline.
  - **Table:** List of detected references within the practice session.
- **Performance View:**
  - **Locked Piano Rolls:** Dual piano rolls (Reference vs. Performance) with synchronized pan/zoom/scroll.
  - **Analytical Mode Dropdown:** Toggles the color-coding scheme of the notes (see Section 4).
  - **Hover States:** Hovering over a performance note highlights the aligned reference note (dimming the rest) and displays a mode-specific tooltip.
  - **Statistics Block:** Contextual stats based on the selected mode (e.g., error distribution histograms).
- **Reference View:**
  - **Aggregated Piano Roll:** Displays the reference piece, but notes are colored based on the *average error* across all historically recorded performances.
  - **"Trouble Spots" Mode:** Highlights consistently missed or poorly timed notes (e.g., notes where mean error $\mu > \text{threshold}$ and variance $\sigma^2$ is low).
  - **Trend Timeline:** A line/scatter plot (dots with a fitted smooth curve) showing the evolution of the average error metric over time.
  - **Performance History:** Table of all recorded practices for this specific reference.

---

## 3. Backend Functions & Algorithms

### 3.1 Coarse Alignment

- **Process:** Extract the first 50 notes of the target reference. Convolve this sequence against the entire uploaded practice sequence using parallel processing.
- **Thresholding:** If a match falls below the predefined error tolerance, the algorithm seeks the end of the reference sequence in a similar manner to establish segment boundaries.

### 3.2 Fine-Grained Alignment

- **Process:** Maps the performance segment to the reference.
- **Current Method:** Dynamic Time Warping (DTW) with local window sorting (sorting notes within an 80ms window by pitch to handle chord asynchrony).
- **Note:** As current performance is unsatisfactory, this pipeline requires architectural flexibility to test alternative distance metrics or heuristics.

### 3.3 Note-Level Scoring

Upon successful alignment, the backend must generate and store the following metadata payload per note:

- `cluster_id`
- `signed_timing_error`
- `pitch_mismatch_error`
- `duration_error`
- `dynamic_jerkiness`
- `tempo_evenness`
- `error_cost` (A weighted composite score of all errors)
- `ref_note_index`
- `expected_start_time`

---

## 4. Analytical Modes

*General UI Rule: Across all modes, extra and missed notes are rendered in **orange**. Tooltips provide raw data on hover.*

- **Timing:** Measures the precise temporal deviation. Calculates the expected time based on a window of preceding notes, adjusted by the base time offset and scaled by the local tempo ratio: $Ratio = \frac{Tempo_{performance}}{Tempo_{reference}}$.
- **Togetherness:** Groups reference notes occurring within a $<50\text{ms}$ window into a cluster.
  - *Metric:* Temporal offset of a note $t_n$ from the cluster's average onset time $\bar{t}_{cluster}$.
  - *UI:* Hovering over one note in the cluster highlights the entire cluster across both piano rolls. Non-cluster notes are unobtrusive/gray.
- **Pitch / Accuracy:** * *Metric:* Absolute semitone difference between performance note and aligned reference note.
  - *UI:* Correct notes are dark gray. Incorrect notes scale in "redness" based on severity (1 semitone, 2-3 semitones, 4+ semitones).
- **Note Velocity:** * *UI:* Visualizes onset velocity. Notes louder than the mean scale in degrees of red; notes quieter than the mean scale in degrees of blue.
- **Dynamic Evenness:** Measures the smoothness of velocity transitions.
  - *Proposed Metric:* Can be calculated using the discrete second derivative ("jerk") of the velocity sequence, $\Delta^2 v_n = v_{n+1} - 2v_n + v_{n-1}$, or by measuring the variance of velocities within a localized 50ms window. High variance = low evenness.
- **Tempo Evenness:** Measures the stability of the playing speed.
  - *Proposed Metric:* Track the change in the local time ratio. Let the ratio at note $n$ be $R_n = \frac{t_{p,n} - t_{p, n-10}}{t_{r,n} - t_{r, n-10}}$. Tempo evenness is determined by the variance or the first derivative of $R_n$ over time. A constant $R_n$ (even if it equals 0.5) indicates high evenness.

---

Regarding the backend alignment—since the standard DTW with local window sorting wasn't entirely satisfactory for handling sequence variations and polyphony, would you like to explore alternative sequence alignment algorithms (like an adapted Needleman-Wunsch or a Hidden Markov Model approach) to include in the PRD's technical requirements?