// Pure helpers for the Web Audio MIDI playback scheduler (see
// hooks/useMidiPlayback.js). Everything here is in seconds and has no
// dependency on the Web Audio API, so it can be unit-tested directly.

// The scheduler wakes every TICK_SECONDS and schedules every note whose
// start falls in the next LOOKAHEAD_SECONDS of playback time.
export const TICK_SECONDS = 0.05
export const LOOKAHEAD_SECONDS = 0.2

export const ATTACK_SECONDS = 0.005
export const RELEASE_SECONDS = 0.08

// Peak gain of a velocity-127 note. Kept well below 1 so dense chords do not
// clip when summed at the destination.
export const MAX_NOTE_GAIN = 0.15

export const midiToFrequency = (pitch) => 440 * 2 ** ((pitch - 69) / 12)

export const velocityToGain = (velocity) => {
  const v = Number.isFinite(velocity) ? Math.min(Math.max(velocity, 0), 127) : 0
  return (v / 127) * MAX_NOTE_GAIN
}

// Drop notes without usable times/pitch and sort by start time (stable for
// ties), so notesDueInWindow can binary-search.
export const prepareNotes = (notes) =>
  (notes || [])
    .filter((n) => n && Number.isFinite(n.start_time) && Number.isFinite(n.pitch))
    .map((n) => ({
      pitch: n.pitch,
      start_time: n.start_time,
      end_time: Number.isFinite(n.end_time) ? Math.max(n.end_time, n.start_time) : n.start_time,
      velocity: n.velocity,
    }))
    .sort((a, b) => a.start_time - b.start_time)

// First index whose start_time >= t (sortedNotes.length if none).
export const lowerBound = (sortedNotes, t) => {
  let lo = 0
  let hi = sortedNotes.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (sortedNotes[mid].start_time < t) lo = mid + 1
    else hi = mid
  }
  return lo
}

// Notes whose *start* lies in the half-open window [t0, t1). Consecutive
// scheduler ticks use windows that share an edge ([a, b) then [b, c)), so the
// half-open rule schedules every note exactly once.
//
// Only onsets count: a note that started before t0 and is still sounding at
// t0 is NOT returned. This is the mid-note rule for play(from)/seek(from) --
// playback starting inside a held note does not re-attack it; it starts with
// the next onset at or after `from` (a note starting exactly at `from` plays).
export const notesDueInWindow = (sortedNotes, t0, t1) => {
  if (!(t1 > t0)) return []
  const start = lowerBound(sortedNotes, t0)
  const due = []
  for (let i = start; i < sortedNotes.length && sortedNotes[i].start_time < t1; i += 1) {
    due.push(sortedNotes[i])
  }
  return due
}

// Playback time at which everything has finished sounding (last note-off plus
// release), or null when there are no notes.
export const playbackEndTime = (sortedNotes) => {
  if (sortedNotes.length === 0) return null
  let end = -Infinity
  for (const n of sortedNotes) end = Math.max(end, n.end_time)
  return end + RELEASE_SECONDS
}
