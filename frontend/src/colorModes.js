/**
 * Client-side analytical-mode coloring.
 *
 * The old backend pre-computed per-note colors server-side via dedicated
 * /visualization endpoints. The new backend only returns raw error metrics
 * (see backend/app/schemas/note.py AlignedNote), so this module turns those
 * raw fields into the same { color, opacity, hover_text } shape PianoRollPlot
 * already expects (it's a "dumb renderer" -- see PianoRollPlot.jsx) -- no
 * changes needed there beyond who supplies the colors.
 *
 * Thresholds below are reasonable starting points, not measured against real
 * practice data -- expect to retune them, the same way the backend aligner's
 * thresholds needed real-data tuning.
 */

// Signed 7-band scale, reused across every mode that has a meaningful
// direction (early/late, quiet/loud, too-short/too-long): blue = negative,
// gray = neutral, red = positive.
const BAND_COLORS = {
  '---': '#1919CD',
  '--': '#2D2DA5',
  '-': '#41417D',
  0: '#555555',
  '+': '#7D4141',
  '++': '#A52D2D',
  '+++': '#CD1919',
}

export const MISSED_COLOR = '#9e9e9e'
export const EXTRA_COLOR = '#ffa726'
// Further attacks of a written ornament (e.g. inside a trill): not mistakes.
export const ORNAMENT_COLOR = '#7e57c2'
export const UNCLUSTERED_COLOR = '#bdbdbd'

export const VIZ_MODE_OPTIONS = [
  { value: 'pitch', label: 'Pitch / Wrong Notes' },
  { value: 'timing', label: 'Timing Accuracy' },
  { value: 'dynamics', label: 'Dynamic evenness' },
  { value: 'evenness', label: 'Tempo evenness' },
  { value: 'velocity', label: 'Note velocity' },
  { value: 'cluster', label: 'Cluster tracking (togetherness)' },
  { value: 'duration', label: 'Duration' },
]

function magnitudeBand(absValue, [low, mid, high]) {
  if (!Number.isFinite(absValue)) return '0'
  if (absValue <= low) return '0'
  if (absValue <= mid) return '+'
  if (absValue <= high) return '++'
  return '+++'
}

const NEGATIVE_BAND = { '+': '-', '++': '--', '+++': '---' }

function signedBand(value, thresholds) {
  const band = magnitudeBand(Math.abs(value), thresholds)
  if (band === '0' || value >= 0) return band
  return NEGATIVE_BAND[band]
}

function midiToNoteName(midi) {
  if (typeof midi !== 'number' || Number.isNaN(midi)) return ''
  const names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
  const noteIndex = ((midi % 12) + 12) % 12
  const octave = Math.floor(midi / 12) - 1
  return `${names[noteIndex]}${octave}`
}

function mean(values) {
  if (!values.length) return 0
  return values.reduce((sum, v) => sum + v, 0) / values.length
}

// --- Per-mode value extraction -------------------------------------------
// Each mode maps a merged AlignedNote-shaped note to a { value, signed,
// thresholds, describe } config. `value` is null when the note doesn't carry
// this metric (e.g. a missed/extra note never reaches here -- see below).

function pitchMode(note) {
  const value = note.pitch_mismatch_error
  return {
    value,
    signed: true,
    thresholds: [0, 1, 3], // correct / 1 semitone / 2-3 semitones / 4+ semitones, per PRD
    describe: (v) => (v === 0 ? 'correct pitch' : `${Math.abs(v).toFixed(0)} semitone(s) too ${v > 0 ? 'high' : 'low'}`),
  }
}

function timingMode(note) {
  return {
    value: note.signed_timing_error,
    signed: true,
    thresholds: [20, 50, 100], // ms
    describe: (v) => `${v > 0 ? '+' : ''}${v.toFixed(0)}ms`,
  }
}

function durationMode(note) {
  return {
    value: note.duration_error,
    signed: true,
    thresholds: [30, 80, 200], // ms
    describe: (v) => `${v > 0 ? '+' : ''}${v.toFixed(0)}ms duration`,
  }
}

function dynamicsMode(note) {
  // null = not measured: the note has no same-register neighbour on one side
  // (backend compute_dynamic_jerkiness), which is not the same as smooth.
  if (note.dynamic_jerkiness == null) {
    return { value: null, notMeasured: 'jerkiness not measured (no same-register neighbour)' }
  }
  return {
    value: note.dynamic_jerkiness,
    signed: false,
    thresholds: [0.05, 0.15, 0.35],
    describe: (v) => `jerkiness ${v.toFixed(2)}`,
  }
}

function evennessMode(note) {
  // Signed change in local tempo ratio vs. the previous note (see
  // compute_tempo_ratio_delta) -- unlike tempo_evenness (an unsigned 0-1
  // smoothness score that also feeds compute_error_cost server-side and
  // must stay unsigned), this field exists purely to give this mode a
  // direction, mirroring dev's "Slowing"/"Accelerating" legend.
  return {
    value: note.tempo_ratio_delta,
    signed: true,
    thresholds: [0.01, 0.02, 0.05],
    describe: (v) => `${v > 0 ? 'accelerating' : v < 0 ? 'slowing' : 'steady'} (${v > 0 ? '+' : ''}${v.toFixed(3)} tempo ratio)`,
  }
}

// Velocity and cluster/togetherness need a baseline computed across the
// whole note set (mean velocity, per-cluster mean onset) before any single
// note's value is meaningful -- built once per applyColorMode() call below.

function buildVelocityBaseline(notes) {
  const baseline = mean(notes.map((n) => n.velocity).filter((v) => Number.isFinite(v)))
  return { velocityMean: baseline }
}

function velocityMode(note, { velocityMean }) {
  const value = Number.isFinite(note.velocity) ? note.velocity - velocityMean : null
  return {
    value,
    signed: true,
    thresholds: [5, 15, 30],
    describe: (v) => `velocity ${note.velocity} (${v > 0 ? '+' : ''}${v.toFixed(0)} vs avg)`,
  }
}

function buildClusterBaseline(notes) {
  const onsetsByCluster = new Map()
  for (const note of notes) {
    if (note.cluster_id == null) continue
    if (!onsetsByCluster.has(note.cluster_id)) onsetsByCluster.set(note.cluster_id, [])
    onsetsByCluster.get(note.cluster_id).push(note.start_time ?? note.onset ?? 0)
  }
  const meanByCluster = new Map()
  for (const [clusterId, onsets] of onsetsByCluster) {
    meanByCluster.set(clusterId, mean(onsets))
  }
  return { clusterMeanOnset: meanByCluster }
}

function clusterMode(note, { clusterMeanOnset }) {
  if (note.cluster_id == null || !clusterMeanOnset.has(note.cluster_id)) {
    return { value: null, unclustered: true }
  }
  const onset = note.start_time ?? note.onset ?? 0
  const value = onset - clusterMeanOnset.get(note.cluster_id) // onset/start_time are already in ms at this stage
  return {
    value,
    signed: true,
    thresholds: [10, 25, 50],
    describe: (v) => `${v > 0 ? '+' : ''}${v.toFixed(0)}ms from cluster onset`,
  }
}

const MODE_HANDLERS = {
  pitch: { compute: pitchMode },
  timing: { compute: timingMode },
  duration: { compute: durationMode },
  dynamics: { compute: dynamicsMode },
  evenness: { compute: evennessMode },
  velocity: { compute: velocityMode, buildBaseline: buildVelocityBaseline },
  cluster: { compute: clusterMode, buildBaseline: buildClusterBaseline },
}

function colorForResult({ value, signed, thresholds, unclustered, notMeasured }) {
  if (unclustered || notMeasured) return UNCLUSTERED_COLOR
  if (value == null || !Number.isFinite(value)) return BAND_COLORS[0]
  const band = signed ? signedBand(value, thresholds) : magnitudeBand(Math.abs(value), thresholds)
  return BAND_COLORS[band]
}

function isMissedReferenceNote(note) {
  // Backend only copies metric fields onto reference notes that were
  // actually matched by some performance note (see
  // backend/app/api/routes/practices.py _build_performance_detail_response).
  return note.signed_timing_error == null && note.pitch_mismatch_error == null
}

function isExtraPerformanceNote(note) {
  return note.ref_note_index == null && note.ornament_ref_note_index == null
}

function isOrnamentNote(note) {
  return note.ref_note_index == null && note.ornament_ref_note_index != null
}

// Appended to hover_text for every note that carries a cluster_id, regardless
// of vizType, so the chord-cluster grouping is visible no matter which
// analytical mode is selected -- not just when vizType === 'cluster'.
function clusterTag(note) {
  return note.cluster_id != null ? ` • cluster #${note.cluster_id}` : ''
}

function colorOneNote(note, mode, baseline, { missed = false, extra = false, ornament = false } = {}) {
  if (missed) {
    return { color: MISSED_COLOR, opacity: 1, hover_text: `Missed: pitch ${note.pitch} (${midiToNoteName(note.pitch)})${clusterTag(note)}` }
  }
  if (ornament) {
    return { color: ORNAMENT_COLOR, opacity: 1, hover_text: `Ornament note: pitch ${note.pitch} (${midiToNoteName(note.pitch)})${clusterTag(note)}` }
  }
  if (extra) {
    return { color: EXTRA_COLOR, opacity: 1, hover_text: `Extra note: pitch ${note.pitch} (${midiToNoteName(note.pitch)})${clusterTag(note)}` }
  }
  const handler = MODE_HANDLERS[mode] || MODE_HANDLERS.timing
  const result = handler.compute(note, baseline)
  const color = colorForResult(result)
  const detail = result.unclustered
    ? 'not part of a chord cluster'
    : result.notMeasured
      ? result.notMeasured
      : result.value == null
        ? 'no data'
        : result.describe(result.value)
  return {
    color,
    opacity: 1,
    hover_text: `Pitch ${note.pitch} (${midiToNoteName(note.pitch)}) • ${detail}${clusterTag(note)}`,
  }
}

function toViewModel(note, style) {
  return {
    ref_note_index: note.ref_note_index ?? null,
    perf_note_index: note.perf_note_index ?? note.note_index ?? null,
    cluster_id: note.cluster_id ?? null,
    pitch: note.pitch,
    start_time: note.start_time ?? note.onset,
    end_time: note.end_time ?? note.onset + (note.duration ?? 0),
    velocity: note.velocity,
    ...style,
  }
}

/**
 * Color a single performance's reference/performance note pairs for one
 * analytical mode. Input notes are the AlignedNote-shaped objects returned
 * by api/client.js's getSegmentPerformance/getReferencePerformance (already
 * carrying start_time/end_time).
 */
export function colorPerformanceNotes({ referenceNotes = [], performanceNotes = [], vizType }) {
  const handler = MODE_HANDLERS[vizType] || MODE_HANDLERS.timing
  const baseline = handler.buildBaseline ? handler.buildBaseline(performanceNotes) : {}
  const referenceBaseline = handler.buildBaseline ? handler.buildBaseline(referenceNotes) : {}

  const refByIndex = new Map(referenceNotes.map((n) => [n.ref_note_index, n]))

  const coloredReference = referenceNotes.map((note, index) => {
    const missed = isMissedReferenceNote(note)
    return toViewModel(
      { ...note, ref_note_index: note.ref_note_index ?? note.note_index ?? index },
      colorOneNote(note, vizType, referenceBaseline, { missed }),
    )
  })

  const coloredPerformance = performanceNotes.map((note, index) => {
    const extra = isExtraPerformanceNote(note)
    const style = colorOneNote(note, vizType, baseline, { extra, ornament: isOrnamentNote(note) })
    const refNote = note.ref_note_index != null ? refByIndex.get(note.ref_note_index) : null
    return {
      ...toViewModel(
        { ...note, perf_note_index: note.perf_note_index ?? note.note_index ?? index },
        style,
      ),
      ref_start_time: refNote ? (refNote.start_time ?? refNote.onset) : null,
      ref_end_time: refNote ? (refNote.end_time ?? refNote.onset + (refNote.duration ?? 0)) : null,
    }
  })

  return { referenceNotes: coloredReference, performanceNotes: coloredPerformance }
}

// --- Aggregated reference-view coloring -----------------------------------
// The Reference Details page colors notes by their HISTORICAL average across
// every past performance (HistoricalNoteAverage), not one performance's raw
// metrics -- a different, smaller field set. Only modes with a matching
// historical field are supported; everything else falls back to a neutral
// color rather than fabricating data that isn't there.

const HISTORICAL_MODE_HANDLERS = {
  pitch: {
    thresholds: [0, 1, 3],
    signed: true,
    getValue: (avg) => avg.avg_pitch_mismatch,
    describe: (v) => (v === 0 ? 'usually correct pitch' : `avg ${Math.abs(v).toFixed(1)} semitone(s) too ${v > 0 ? 'high' : 'low'}`),
  },
  timing: {
    thresholds: [20, 50, 100],
    signed: true,
    getValue: (avg) => avg.avg_timing_error,
    describe: (v) => `avg timing ${v > 0 ? '+' : ''}${v.toFixed(0)}ms`,
  },
  dynamics: {
    thresholds: [0.05, 0.15, 0.35],
    signed: false,
    getValue: (avg) => avg.avg_jerkiness,
    describe: (v) => `avg jerkiness ${v?.toFixed(2)}`,
  },
  evenness: {
    thresholds: [0.05, 0.15, 0.35],
    signed: false,
    getValue: (avg) => (avg.avg_tempo_evenness != null ? 1 - avg.avg_tempo_evenness : null),
    describe: (v) => `avg tempo evenness ${(1 - v).toFixed(2)}`,
  },
  // Deviation of this note's historical average velocity from the piece's
  // own historical average velocity across all notes -- same "deviation
  // from a baseline" shape as the single-performance velocityMode above,
  // just computed from HistoricalNoteAverage.avg_velocity instead of raw
  // performance-note velocities.
  velocity: {
    thresholds: [5, 15, 30],
    signed: true,
    buildBaseline: (averages) => ({
      velocityMean: mean(averages.map((avg) => avg.avg_velocity).filter((v) => Number.isFinite(v))),
    }),
    getValue: (avg, { velocityMean }) => (Number.isFinite(avg.avg_velocity) ? avg.avg_velocity - velocityMean : null),
    describe: (v) => `avg velocity ${v > 0 ? '+' : ''}${v.toFixed(0)} vs piece avg`,
  },
  duration: {
    thresholds: [30, 80, 200],
    signed: true,
    getValue: (avg) => avg.avg_duration_error,
    describe: (v) => `avg ${v > 0 ? '+' : ''}${v.toFixed(0)}ms duration`,
  },
  cluster: {
    thresholds: [0.15, 0.35, 0.6],
    signed: false,
    getValue: (avg) => (avg.avg_togetherness != null ? 1 - avg.avg_togetherness : null),
    describe: (v) => `avg togetherness ${(1 - v).toFixed(2)}`,
  },
  // "Trouble spots": composite mean error, PRD's default aggregated view.
  overall: {
    thresholds: [0.15, 0.3, 0.5],
    signed: false,
    getValue: (avg) => avg.mean_error,
    describe: (v) => `avg error ${v?.toFixed(2)}`,
  },
}

/**
 * Color reference notes for the aggregated "trouble spots" view.
 */
export function colorHistoricalReferenceNotes({ referenceNotes = [], historicalNoteAverages = [], vizType }) {
  const handler = HISTORICAL_MODE_HANDLERS[vizType] || HISTORICAL_MODE_HANDLERS.overall
  const baseline = handler.buildBaseline ? handler.buildBaseline(historicalNoteAverages) : {}
  const byIndex = new Map(historicalNoteAverages.map((avg) => [avg.ref_note_index, avg]))

  return referenceNotes.map((note, index) => {
    // GET /references/{id} returns plain NoteEvent objects (no note_index
    // field) sorted by note_index server-side, so array position IS the
    // ref_note_index -- fall back to it unless the caller passed
    // AlignedNote-shaped objects that already carry an explicit index.
    const refIndex = note.ref_note_index ?? note.note_index ?? index
    const avg = byIndex.get(refIndex)
    if (!avg) {
      return toViewModel(note, {
        color: BAND_COLORS[0],
        opacity: 1,
        hover_text: `Pitch ${note.pitch} (${midiToNoteName(note.pitch)}) • never practiced`,
      })
    }
    const value = handler.getValue(avg, baseline)
    const color = colorForResult({ value, signed: handler.signed, thresholds: handler.thresholds })
    const detail = value == null ? 'no data' : handler.describe(value)
    return toViewModel(note, {
      color,
      opacity: 1,
      hover_text: `Pitch ${note.pitch} (${midiToNoteName(note.pitch)}) • ${detail}`,
    })
  })
}
