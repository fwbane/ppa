import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import {
  LOOKAHEAD_SECONDS,
  MAX_NOTE_GAIN,
  RELEASE_SECONDS,
  TICK_SECONDS,
  lowerBound,
  midiToFrequency,
  notesDueInWindow,
  playbackEndTime,
  prepareNotes,
  velocityToGain,
} from '../midiScheduler.js'
import useMidiPlayback from '../hooks/useMidiPlayback.js'

const note = (pitch, start_time, end_time, velocity = 100) => ({ pitch, start_time, end_time, velocity })

describe('notesDueInWindow', () => {
  const sorted = prepareNotes([note(64, 1.0, 1.5), note(60, 0.0, 2.0), note(67, 0.2, 0.3), note(72, 1.0, 1.1)])

  it('returns notes whose onset is in the half-open window [t0, t1)', () => {
    expect(notesDueInWindow(sorted, 0.0, 0.2).map((n) => n.pitch)).toEqual([60])
    // 0.2 is excluded from [0, 0.2) and included in [0.2, 0.4)
    expect(notesDueInWindow(sorted, 0.2, 0.4).map((n) => n.pitch)).toEqual([67])
    expect(notesDueInWindow(sorted, 0.4, 1.0)).toEqual([])
    // simultaneous onsets (a chord) come out together
    expect(notesDueInWindow(sorted, 1.0, 1.2).map((n) => n.pitch).sort()).toEqual([64, 72])
  })

  it('schedules every note exactly once across consecutive tick windows', () => {
    const many = prepareNotes(Array.from({ length: 50 }, (_, i) => note(60 + (i % 12), i * 0.05, i * 0.05 + 0.1)))
    const seen = []
    for (let t = 0; t < 3; t += TICK_SECONDS) {
      seen.push(...notesDueInWindow(many, t, t + TICK_SECONDS))
    }
    expect(seen).toHaveLength(50)
    expect(new Set(seen).size).toBe(50)
  })

  it('does not return a note already sounding at t0 (mid-note start is not re-attacked)', () => {
    // The C (60) is held from 0 to 2 s; starting at 0.5 s skips it.
    expect(notesDueInWindow(sorted, 0.5, 0.5 + LOOKAHEAD_SECONDS)).toEqual([])
    expect(notesDueInWindow(sorted, 0.5, 1.5).map((n) => n.pitch).sort()).toEqual([64, 72])
  })

  it('returns nothing for an empty or inverted window', () => {
    expect(notesDueInWindow(sorted, 1.0, 1.0)).toEqual([])
    expect(notesDueInWindow(sorted, 2.0, 1.0)).toEqual([])
    expect(notesDueInWindow([], 0, 10)).toEqual([])
  })
})

describe('scheduler helpers', () => {
  it('prepareNotes sorts by onset and drops notes without usable times', () => {
    const sorted = prepareNotes([note(62, 2, 3), { pitch: 61, start_time: NaN, end_time: 1 }, note(60, 1, 0.5), null])
    expect(sorted.map((n) => n.pitch)).toEqual([60, 62])
    // end before start is clamped to a zero-length note
    expect(sorted[0].end_time).toBe(1)
  })

  it('lowerBound finds the first onset at or after t', () => {
    const sorted = prepareNotes([note(60, 0, 1), note(62, 1, 2), note(64, 1, 2), note(65, 3, 4)])
    expect(lowerBound(sorted, -1)).toBe(0)
    expect(lowerBound(sorted, 1)).toBe(1)
    expect(lowerBound(sorted, 1.5)).toBe(3)
    expect(lowerBound(sorted, 10)).toBe(4)
  })

  it('maps pitch to equal-tempered frequency and velocity to gain', () => {
    expect(midiToFrequency(69)).toBeCloseTo(440)
    expect(midiToFrequency(60)).toBeCloseTo(261.626, 2)
    expect(velocityToGain(127)).toBeCloseTo(MAX_NOTE_GAIN)
    expect(velocityToGain(64)).toBeCloseTo((64 / 127) * MAX_NOTE_GAIN)
    expect(velocityToGain(undefined)).toBe(0)
  })

  it('playbackEndTime is the last note-off plus release', () => {
    expect(playbackEndTime([])).toBeNull()
    expect(playbackEndTime(prepareNotes([note(60, 0, 5), note(62, 1, 2)]))).toBeCloseTo(5 + RELEASE_SECONDS)
  })
})

// Minimal fake of the parts of the Web Audio API the hook uses. The audio
// clock is driven by hand via `ctx.currentTime`.
class FakeAudioContext {
  static instances = []

  constructor() {
    this.currentTime = 0
    this.state = 'running'
    this.destination = {}
    this.oscillators = []
    FakeAudioContext.instances.push(this)
  }

  createGain() {
    return {
      gain: { value: 1, setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn(), setTargetAtTime: vi.fn() },
      connect: vi.fn((n) => n),
      disconnect: vi.fn(),
    }
  }

  createDynamicsCompressor() {
    const param = () => ({ value: 0 })
    this.limiter = {
      threshold: param(),
      knee: param(),
      ratio: param(),
      attack: param(),
      release: param(),
      connect: vi.fn((n) => n),
      disconnect: vi.fn(),
    }
    return this.limiter
  }

  createOscillator() {
    const osc = {
      type: 'sine',
      frequency: { value: 0 },
      connect: vi.fn((n) => n),
      disconnect: vi.fn(),
      start: vi.fn(),
      stop: vi.fn(),
      onended: null,
    }
    this.oscillators.push(osc)
    return osc
  }

  resume() {
    this.state = 'running'
    return Promise.resolve()
  }

  close() {
    this.state = 'closed'
    return Promise.resolve()
  }
}

describe('useMidiPlayback', () => {
  const notes = [note(60, 0, 0.5, 127), note(64, 0.5, 1.0, 64), note(67, 1.0, 1.5)]

  beforeEach(() => {
    FakeAudioContext.instances = []
    vi.stubGlobal('AudioContext', FakeAudioContext)
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'requestAnimationFrame', 'cancelAnimationFrame'] })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  const advance = (ctx, seconds) => {
    act(() => {
      ctx.currentTime += seconds
      vi.advanceTimersByTime(seconds * 1000)
    })
  }

  it('schedules only the notes inside the lookahead window, as triangle oscillators', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]

    expect(result.current.isPlaying).toBe(true)
    expect(ctx.oscillators).toHaveLength(1)
    expect(ctx.oscillators[0].type).toBe('triangle')
    expect(ctx.oscillators[0].frequency.value).toBeCloseTo(midiToFrequency(60))

    advance(ctx, 0.4)
    expect(ctx.oscillators).toHaveLength(2)
    expect(result.current.currentTime).toBeGreaterThan(0)
  })

  it('starting mid-note skips the held note and starts with the next onset', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0.25))
    const ctx = FakeAudioContext.instances[0]
    expect(ctx.oscillators).toHaveLength(0)
    advance(ctx, 0.2)
    expect(ctx.oscillators.map((o) => Math.round(o.frequency.value))).toEqual([Math.round(midiToFrequency(64))])
  })

  it('pause fades out, stops and disconnects every voice and keeps the position; seek while paused only moves it', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    advance(ctx, 0.4)
    const scheduled = [...ctx.oscillators]

    act(() => result.current.pause())
    expect(result.current.isPlaying).toBe(false)
    // Each voice is stopped just after the click-free fade-out and
    // disconnects itself once it has ended.
    for (const osc of scheduled) {
      expect(osc.stop.mock.calls.at(-1)[0]).toBeGreaterThan(ctx.currentTime)
      expect(osc.stop.mock.calls.at(-1)[0]).toBeLessThan(ctx.currentTime + 0.05)
      expect(osc.disconnect).not.toHaveBeenCalled()
      osc.onended()
      expect(osc.disconnect).toHaveBeenCalled()
    }
    const pausedAt = result.current.currentTime
    advance(ctx, 1)
    expect(ctx.oscillators).toHaveLength(scheduled.length)
    expect(result.current.currentTime).toBe(pausedAt)

    act(() => result.current.seek(1.0))
    expect(result.current.currentTime).toBe(1.0)
    expect(result.current.isPlaying).toBe(false)
    expect(ctx.oscillators).toHaveLength(scheduled.length)

    // play() resumes from the sought position
    act(() => result.current.play())
    expect(ctx.oscillators.at(-1).frequency.value).toBeCloseTo(midiToFrequency(67))
  })

  it('stops by itself after the last note releases', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    for (let i = 0; i < 40; i += 1) advance(ctx, 0.05)
    expect(result.current.isPlaying).toBe(false)
    expect(result.current.currentTime).toBeCloseTo(1.5 + RELEASE_SECONDS)
    expect(ctx.oscillators).toHaveLength(3)
  })

  it('stops by itself even when animation frames never run (hidden tab)', () => {
    // Only the interval fires; requestAnimationFrame callbacks never run.
    vi.stubGlobal('requestAnimationFrame', () => 0)
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    for (let i = 0; i < 40; i += 1) advance(ctx, 0.05)
    expect(result.current.isPlaying).toBe(false)
    expect(result.current.currentTime).toBeCloseTo(1.5 + RELEASE_SECONDS)
  })

  it('drops notes that are long overdue when a tick runs late, instead of bunching them', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    expect(ctx.oscillators).toHaveLength(1)
    // The scheduler stalls for 1.1 s (throttled timers): the 0.5 s onset is
    // 0.55 s overdue and is dropped; the 1.0 s onset (50 ms overdue) plays now.
    act(() => {
      ctx.currentTime += 1.1
      vi.advanceTimersByTime(TICK_SECONDS * 1000)
    })
    expect(ctx.oscillators.map((o) => Math.round(o.frequency.value))).toEqual([
      Math.round(midiToFrequency(60)),
      Math.round(midiToFrequency(67)),
    ])
    expect(ctx.oscillators[1].start).toHaveBeenCalledWith(ctx.currentTime)
  })

  it('routes the mix through a limiter', () => {
    const { result } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    expect(ctx.limiter.connect).toHaveBeenCalledWith(ctx.destination)
    expect(ctx.limiter.ratio.value).toBeGreaterThanOrEqual(10)
  })

  it('unmount stops everything and closes the context', () => {
    const { result, unmount } = renderHook(() => useMidiPlayback(notes))
    act(() => result.current.play(0))
    const ctx = FakeAudioContext.instances[0]
    const osc = ctx.oscillators[0]
    unmount()
    expect(osc.stop).toHaveBeenCalled()
    expect(osc.disconnect).toHaveBeenCalled()
    expect(ctx.state).toBe('closed')
  })

  it('a new notes array stops playback', () => {
    const { result, rerender } = renderHook(({ n }) => useMidiPlayback(n), { initialProps: { n: notes } })
    act(() => result.current.play(0))
    const osc = FakeAudioContext.instances[0].oscillators[0]
    rerender({ n: [...notes] })
    expect(result.current.isPlaying).toBe(false)
    expect(osc.stop).toHaveBeenCalled()
  })
})
