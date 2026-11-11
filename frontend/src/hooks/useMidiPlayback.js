import * as React from 'react'
import {
  ATTACK_SECONDS,
  LOOKAHEAD_SECONDS,
  RELEASE_SECONDS,
  TICK_SECONDS,
  midiToFrequency,
  notesDueInWindow,
  playbackEndTime,
  prepareNotes,
  velocityToGain,
} from '../midiScheduler.js'

// Small delay between pressing play and the first scheduled sound, so the
// first notes are not scheduled in the past while the context spins up.
const START_DELAY_SECONDS = 0.05

// A tick that runs late (main-thread jank, or a hidden tab whose timers are
// clamped to >= 1 s) finds onsets that are already in the past. Up to this much
// lateness the note is played right away; beyond it the note is dropped, so a
// stalled scheduler never fires a burst of stale notes all at once.
const MAX_LATE_SECONDS = 0.1

// pause()/seek()/play() fade the master gain out over a few milliseconds
// before the oscillators stop, so cutting sounding notes does not click.
const FADE_TIME_CONSTANT_SECONDS = 0.005
const FADE_SECONDS = 0.03

const getAudioContextClass = () =>
  typeof window === 'undefined' ? null : window.AudioContext || window.webkitAudioContext || null

/**
 * Synthesizes MIDI notes in the browser with the Web Audio API.
 *
 * `notes`: [{ pitch, start_time, end_time, velocity }] with times in SECONDS
 * (pages convert from the backend's milliseconds before calling this hook).
 *
 * Returns { isPlaying, currentTime, play(fromSeconds?), pause(), seek(seconds) }.
 *
 * Scheduling is a lookahead loop: every TICK_SECONDS it schedules, on the
 * audio clock, the notes whose onsets fall in the next LOOKAHEAD_SECONDS
 * (notesDueInWindow). currentTime is refreshed every animation frame.
 *
 * Semantics:
 * - play(from) starts at `from`; play() resumes at the last position.
 *   Starting inside a held note does not re-attack it -- only onsets at or
 *   after `from` sound (see notesDueInWindow).
 * - pause() silences every sounding note (a ~30 ms fade-out, after which the
 *   oscillators stop and their nodes disconnect) and keeps the position, so a
 *   later play() resumes from there (again without re-attacking notes that
 *   were held across the pause).
 * - seek(t) while playing restarts playback at t (same rules as play(t));
 *   while paused it only moves the position.
 * - Playback stops by itself once the last note has released; the position
 *   is left at that end time.
 * - Notes more than MAX_LATE_SECONDS overdue when the scheduler gets to them
 *   (throttled background tab, long main-thread stall) are dropped.
 * - The mix goes through a DynamicsCompressorNode acting as a limiter, so
 *   dense chords do not clip.
 * - A new `notes` array stops playback (position is kept).
 * - Everything is stopped and disconnected on unmount, and the AudioContext
 *   is closed.
 */
export default function useMidiPlayback(notes) {
  const sortedNotes = React.useMemo(() => prepareNotes(notes), [notes])

  const [isPlaying, setIsPlaying] = React.useState(false)
  const [currentTime, setCurrentTime] = React.useState(0)

  // A new notes array stops playback: reset the flag during render (React's
  // "adjust state when a prop changes" pattern); the effect below tears the
  // audio graph down.
  const [notesInUse, setNotesInUse] = React.useState(sortedNotes)
  if (notesInUse !== sortedNotes) {
    setNotesInUse(sortedNotes)
    setIsPlaying(false)
  }

  const sortedRef = React.useRef(sortedNotes)
  const ctxRef = React.useRef(null)
  const masterRef = React.useRef(null)
  const limiterRef = React.useRef(null)
  const voicesRef = React.useRef(new Set())
  const intervalRef = React.useRef(null)
  const rafRef = React.useRef(null)
  // { ctxStart, from, scheduledUpTo, endTime } while playing, else null.
  // Playback time t maps to audio-clock time ctxStart + (t - from).
  const clockRef = React.useRef(null)
  const positionRef = React.useRef(0)

  const playbackNow = React.useCallback(() => {
    const clock = clockRef.current
    const ctx = ctxRef.current
    if (!clock || !ctx) return positionRef.current
    return clock.from + (ctx.currentTime - clock.ctxStart)
  }, [])

  // Stops the scheduler and every voice. With `fade`, the master gain is
  // faded out first and the oscillators stop FADE_SECONDS later (each voice
  // disconnects itself in its `onended`); without it (unmount, new notes)
  // everything is stopped and disconnected synchronously.
  const stopEngine = React.useCallback(({ fade = false } = {}) => {
    if (intervalRef.current != null) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
    if (rafRef.current != null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    const ctx = ctxRef.current
    const master = masterRef.current
    const voices = voicesRef.current
    if (fade && ctx && master && ctx.state === 'running' && voices.size > 0) {
      const now = ctx.currentTime
      master.gain.setTargetAtTime(0, now, FADE_TIME_CONSTANT_SECONDS)
      for (const { osc } of voices) {
        try {
          // A voice that has not started yet (start time after this) never sounds.
          osc.stop(now + FADE_SECONDS)
        } catch {
          // already stopped
        }
      }
    } else {
      for (const { osc, gain } of voices) {
        osc.onended = null
        try {
          osc.stop()
        } catch {
          // already stopped
        }
        osc.disconnect()
        gain.disconnect()
      }
    }
    voices.clear()
    clockRef.current = null
  }, [])

  const ensureContext = React.useCallback(() => {
    if (ctxRef.current) return ctxRef.current
    const AudioContextClass = getAudioContextClass()
    if (!AudioContextClass) return null
    const ctx = new AudioContextClass()
    const master = ctx.createGain()
    master.gain.value = 1
    // Limiter: a 10-note fortissimo chord sums to ~1.5 before this node.
    if (typeof ctx.createDynamicsCompressor === 'function') {
      const limiter = ctx.createDynamicsCompressor()
      limiter.threshold.value = -6
      limiter.knee.value = 6
      limiter.ratio.value = 20
      limiter.attack.value = 0.002
      limiter.release.value = 0.1
      master.connect(limiter)
      limiter.connect(ctx.destination)
      limiterRef.current = limiter
    } else {
      master.connect(ctx.destination)
    }
    ctxRef.current = ctx
    masterRef.current = master
    return ctx
  }, [])

  const scheduleNote = React.useCallback((note) => {
    const ctx = ctxRef.current
    const clock = clockRef.current
    const master = masterRef.current
    if (!ctx || !clock || !master) return

    const ideal = clock.ctxStart + (note.start_time - clock.from)
    if (ideal < ctx.currentTime - MAX_LATE_SECONDS) return
    const when = Math.max(ideal, ctx.currentTime)
    const offAt = when + Math.max(note.end_time - note.start_time, ATTACK_SECONDS)
    const peak = velocityToGain(note.velocity)

    const osc = ctx.createOscillator()
    osc.type = 'triangle'
    osc.frequency.value = midiToFrequency(note.pitch)

    const gain = ctx.createGain()
    gain.gain.setValueAtTime(0, when)
    gain.gain.linearRampToValueAtTime(peak, when + ATTACK_SECONDS)
    gain.gain.setValueAtTime(peak, offAt)
    gain.gain.linearRampToValueAtTime(0, offAt + RELEASE_SECONDS)

    osc.connect(gain)
    gain.connect(master)

    const voice = { osc, gain }
    voicesRef.current.add(voice)
    osc.onended = () => {
      osc.disconnect()
      gain.disconnect()
      voicesRef.current.delete(voice)
    }
    osc.start(when)
    osc.stop(offAt + RELEASE_SECONDS)
  }, [])

  // Ends playback once the last note has released; returns whether it did.
  // Called from both the scheduler tick and the animation frame, because
  // requestAnimationFrame does not run at all in a hidden tab.
  const finishIfEnded = React.useCallback(() => {
    const clock = clockRef.current
    if (!clock || playbackNow() < clock.endTime) return false
    stopEngine()
    positionRef.current = clock.endTime
    setIsPlaying(false)
    setCurrentTime(clock.endTime)
    return true
  }, [playbackNow, stopEngine])

  const tick = React.useCallback(() => {
    const clock = clockRef.current
    if (!clock || finishIfEnded()) return
    const horizon = playbackNow() + LOOKAHEAD_SECONDS
    if (horizon <= clock.scheduledUpTo) return
    for (const note of notesDueInWindow(sortedRef.current, clock.scheduledUpTo, horizon)) {
      scheduleNote(note)
    }
    clock.scheduledUpTo = horizon
  }, [finishIfEnded, playbackNow, scheduleNote])

  // One animation-frame update; returns whether playback is still running.
  const frame = React.useCallback(() => {
    const clock = clockRef.current
    if (!clock || finishIfEnded()) return false
    // Before the start delay has elapsed t is slightly below `from`; clamp.
    positionRef.current = Math.max(playbackNow(), clock.from)
    setCurrentTime(positionRef.current)
    return true
  }, [finishIfEnded, playbackNow])

  const pause = React.useCallback(() => {
    if (clockRef.current) {
      positionRef.current = Math.max(playbackNow(), clockRef.current.from)
    }
    stopEngine({ fade: true })
    setIsPlaying(false)
    setCurrentTime(positionRef.current)
  }, [playbackNow, stopEngine])

  const play = React.useCallback(
    (fromSeconds) => {
      const from = Number.isFinite(fromSeconds) ? fromSeconds : positionRef.current
      stopEngine({ fade: true })
      positionRef.current = from
      setCurrentTime(from)

      const endTime = playbackEndTime(sortedRef.current)
      if (endTime == null || from >= endTime) {
        setIsPlaying(false)
        return
      }
      const ctx = ensureContext()
      if (!ctx) {
        setIsPlaying(false)
        return
      }
      if (ctx.state === 'suspended') ctx.resume()
      // Undo a pause/seek fade-out, after the old voices have stopped
      // (FADE_SECONDS) and before the first new note (START_DELAY_SECONDS).
      masterRef.current?.gain.setValueAtTime(1, ctx.currentTime + (FADE_SECONDS + START_DELAY_SECONDS) / 2)

      clockRef.current = {
        ctxStart: ctx.currentTime + START_DELAY_SECONDS,
        from,
        scheduledUpTo: from,
        endTime,
      }
      setIsPlaying(true)
      tick()
      intervalRef.current = setInterval(tick, TICK_SECONDS * 1000)
      const loop = () => {
        if (frame()) rafRef.current = requestAnimationFrame(loop)
      }
      rafRef.current = requestAnimationFrame(loop)
    },
    [ensureContext, frame, stopEngine, tick],
  )

  const seek = React.useCallback(
    (seconds) => {
      if (!Number.isFinite(seconds)) return
      if (clockRef.current) {
        play(seconds)
      } else {
        positionRef.current = seconds
        setCurrentTime(seconds)
      }
    },
    [play],
  )

  // Swap in new notes; tearing down here (cleanup) covers both a notes
  // change and unmount.
  React.useEffect(() => {
    sortedRef.current = sortedNotes
    return () => stopEngine()
  }, [sortedNotes, stopEngine])

  React.useEffect(
    () => () => {
      stopEngine()
      masterRef.current?.disconnect()
      masterRef.current = null
      limiterRef.current?.disconnect()
      limiterRef.current = null
      const ctx = ctxRef.current
      ctxRef.current = null
      if (ctx && ctx.state !== 'closed') ctx.close()
    },
    [stopEngine],
  )

  return { isPlaying, currentTime, play, pause, seek }
}
