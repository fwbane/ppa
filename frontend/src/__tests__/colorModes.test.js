import { describe, it, expect } from 'vitest'
import { colorPerformanceNotes, colorHistoricalReferenceNotes, MISSED_COLOR, EXTRA_COLOR, ORNAMENT_COLOR } from '../colorModes.js'

const perfNote = (overrides) => ({
  note_id: 'p1',
  pitch: 60,
  onset: 0,
  duration: 400,
  start_time: 0,
  end_time: 400,
  velocity: 80,
  ref_note_index: 0,
  signed_timing_error: 0,
  pitch_mismatch_error: 0,
  duration_error: 0,
  dynamic_jerkiness: 0,
  tempo_evenness: 1,
  cluster_id: null,
  ...overrides,
})

const refNote = (overrides) => ({
  note_id: 'r1',
  pitch: 60,
  onset: 0,
  duration: 400,
  start_time: 0,
  end_time: 400,
  velocity: 80,
  ref_note_index: 0,
  signed_timing_error: null,
  pitch_mismatch_error: null,
  duration_error: null,
  dynamic_jerkiness: null,
  tempo_evenness: null,
  cluster_id: null,
  note_index: 0,
  ...overrides,
})

describe('colorPerformanceNotes', () => {
  it('colors a missed reference note distinctly from a matched one', () => {
    // The backend copies metric fields onto a reference note only once some
    // performance note actually matches it (see _build_performance_detail_response) --
    // simulate that here rather than leaving them null.
    const matchedRefNote = refNote({ ref_note_index: 0, signed_timing_error: 0, pitch_mismatch_error: 0 })
    const { referenceNotes } = colorPerformanceNotes({
      referenceNotes: [matchedRefNote, refNote({ ref_note_index: 1, note_index: 1 })],
      performanceNotes: [perfNote({ ref_note_index: 0, signed_timing_error: 0, pitch_mismatch_error: 0 })],
      vizType: 'timing',
    })
    expect(referenceNotes[0].color).not.toBe(MISSED_COLOR) // matched
    expect(referenceNotes[1].color).toBe(MISSED_COLOR) // never referenced by a performance note
  })

  it('colors an unmatched performance note as extra', () => {
    const { performanceNotes } = colorPerformanceNotes({
      referenceNotes: [refNote()],
      performanceNotes: [perfNote({ ref_note_index: null })],
      vizType: 'timing',
    })
    expect(performanceNotes[0].color).toBe(EXTRA_COLOR)
  })

  it('pitch mode bands by semitone severity per the PRD (0 / 1 / 2-3 / 4+)', () => {
    const cases = [0, 1, 2, 4]
    const colors = cases.map((pitch_mismatch_error) => {
      const { performanceNotes } = colorPerformanceNotes({
        referenceNotes: [refNote()],
        performanceNotes: [perfNote({ pitch_mismatch_error })],
        vizType: 'pitch',
      })
      return performanceNotes[0].color
    })
    // Every severity tier should be visually distinct.
    expect(new Set(colors).size).toBe(4)
  })

  it('timing mode uses distinct colors for early vs late by the same magnitude', () => {
    const early = colorPerformanceNotes({
      referenceNotes: [refNote()],
      performanceNotes: [perfNote({ signed_timing_error: -80 })],
      vizType: 'timing',
    }).performanceNotes[0].color
    const late = colorPerformanceNotes({
      referenceNotes: [refNote()],
      performanceNotes: [perfNote({ signed_timing_error: 80 })],
      vizType: 'timing',
    }).performanceNotes[0].color
    expect(early).not.toBe(late)
  })

  it('evenness mode bands the signed tempo ratio change at 0.01 / 0.02 / 0.05', () => {
    const colorFor = (tempo_ratio_delta) =>
      colorPerformanceNotes({
        referenceNotes: [refNote()],
        performanceNotes: [perfNote({ tempo_ratio_delta })],
        vizType: 'evenness',
      }).performanceNotes[0].color
    const steady = colorFor(0)
    // One value inside each tier: steady, slight, moderate, rapid.
    const accelerating = [0.008, 0.015, 0.03, 0.06].map(colorFor)
    const slowing = [-0.008, -0.015, -0.03, -0.06].map(colorFor)
    expect(accelerating[0]).toBe(steady)
    expect(slowing[0]).toBe(steady)
    expect(new Set(accelerating).size).toBe(4)
    expect(new Set(slowing).size).toBe(4)
    // Same magnitude, opposite direction: different colour in every non-steady tier.
    for (const tier of [1, 2, 3]) expect(accelerating[tier]).not.toBe(slowing[tier])
    // Each tier's upper bound is inclusive.
    expect(colorFor(0.01)).toBe(steady)
    expect(colorFor(0.02)).toBe(accelerating[1])
    expect(colorFor(0.05)).toBe(accelerating[2])
  })

  it('velocity mode compares each note against the mean of its own note set', () => {
    const loud = perfNote({ velocity: 120, ref_note_index: 0 })
    const quiet = perfNote({ velocity: 40, ref_note_index: 1, note_id: 'p2' })
    const { performanceNotes } = colorPerformanceNotes({
      referenceNotes: [refNote({ ref_note_index: 0 }), refNote({ ref_note_index: 1, note_index: 1 })],
      performanceNotes: [loud, quiet],
      vizType: 'velocity',
    })
    expect(performanceNotes[0].color).not.toBe(performanceNotes[1].color)
  })

  it('cluster mode leaves unclustered notes visually distinct from an on-time cluster member', () => {
    const clustered = perfNote({ cluster_id: 1, onset: 0, start_time: 0 })
    const solo = perfNote({ cluster_id: null, ref_note_index: 1, note_id: 'p2' })
    const { performanceNotes } = colorPerformanceNotes({
      referenceNotes: [refNote({ ref_note_index: 0 }), refNote({ ref_note_index: 1, note_index: 1 })],
      performanceNotes: [clustered, solo],
      vizType: 'cluster',
    })
    expect(performanceNotes[0].color).not.toBe(performanceNotes[1].color)
  })

  it('dynamics mode shows unmeasured jerkiness as not measured, not as smooth', () => {
    const smooth = perfNote({ dynamic_jerkiness: 0 })
    const unmeasured = perfNote({ dynamic_jerkiness: null, ref_note_index: 1, note_id: 'p2' })
    const { performanceNotes } = colorPerformanceNotes({
      referenceNotes: [refNote({ ref_note_index: 0 }), refNote({ ref_note_index: 1, note_index: 1 })],
      performanceNotes: [smooth, unmeasured],
      vizType: 'dynamics',
    })
    expect(performanceNotes[1].color).not.toBe(performanceNotes[0].color)
    expect(performanceNotes[1].hover_text).toContain('not measured')
    expect(performanceNotes[0].hover_text).toContain('jerkiness 0.00')
  })
})

describe('colorHistoricalReferenceNotes', () => {
  it('falls back to a neutral color for a note never practiced', () => {
    const colored = colorHistoricalReferenceNotes({
      referenceNotes: [refNote({ note_index: 5 })],
      historicalNoteAverages: [],
      vizType: 'timing',
    })
    expect(colored[0].hover_text).toContain('never practiced')
  })

  it('bands a practiced note by its historical mean error', () => {
    const colored = colorHistoricalReferenceNotes({
      referenceNotes: [refNote({ note_index: 0 })],
      historicalNoteAverages: [{ ref_note_index: 0, mean_error: 0.6, avg_timing_error: 5 }],
      vizType: 'overall',
    })
    expect(colored[0].hover_text).toContain('avg error')
  })
})

describe('ornament notes', () => {
  it('are coloured apart from extra notes in every mode', () => {
    const base = { pitch: 71, start_time: 0, end_time: 100, velocity: 64, ref_note_index: null }
    for (const vizType of ['timing', 'pitch', 'velocity']) {
      const { performanceNotes } = colorPerformanceNotes({
        referenceNotes: [],
        performanceNotes: [{ ...base, ornament_ref_note_index: 3 }, base],
        vizType,
      })
      expect(performanceNotes.map((n) => n.color)).toEqual([ORNAMENT_COLOR, EXTRA_COLOR])
      expect(performanceNotes[0].ref_start_time).toBeNull()
    }
  })
})
