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
 * - pause() silences every sounding note immediately, disconnects all nodes
 *   and keeps the position, so a later play() resumes from there (again
 *   without re-attacking notes that were held across the pause).
 * - seek(t) while playing restarts playback at t (same rules as play(t));
 *   while paused it only moves the position.
 * - Playback stops by itself once the last note has released; the position
 *   is left at that end time.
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

  const stopEngine = React.useCallback(() => {
    if (intervalRef.current != null) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
    if (rafRef.current != null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    for (const { osc, gain } of voicesRef.current) {
      osc.onended = null
      try {
        osc.stop()
      } catch {
        // already stopped
      }
      osc.disconnect()
      gain.disconnect()
    }
    voicesRef.current.clear()
    clockRef.current = null
  }, [])

  const ensureContext = React.useCallback(() => {
    if (ctxRef.current) return ctxRef.current
    const AudioContextClass = getAudioContextClass()
    if (!AudioContextClass) return null
    const ctx = new AudioContextClass()
    const master = ctx.createGain()
    master.gain.value = 1
    master.connect(ctx.destination)
    ctxRef.current = ctx
    masterRef.current = master
    return ctx
  }, [])

  const scheduleNote = React.useCallback((note) => {
    const ctx = ctxRef.current
    const clock = clockRef.current
    const master = masterRef.current
    if (!ctx || !clock || !master) return

    const when = Math.max(clock.ctxStart + (note.start_time - clock.from), ctx.currentTime)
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

  const tick = React.useCallback(() => {
    const clock = clockRef.current
    if (!clock) return
    const horizon = playbackNow() + LOOKAHEAD_SECONDS
    if (horizon <= clock.scheduledUpTo) return
    for (const note of notesDueInWindow(sortedRef.current, clock.scheduledUpTo, horizon)) {
      scheduleNote(note)
    }
    clock.scheduledUpTo = horizon
  }, [playbackNow, scheduleNote])

  // One animation-frame update; returns whether playback is still running.
  const frame = React.useCallback(() => {
    const clock = clockRef.current
    if (!clock) return false
    const t = playbackNow()
    if (t >= clock.endTime) {
      stopEngine()
      positionRef.current = clock.endTime
      setIsPlaying(false)
      setCurrentTime(clock.endTime)
      return false
    }
    // Before the start delay has elapsed t is slightly below `from`; clamp.
    positionRef.current = Math.max(t, clock.from)
    setCurrentTime(positionRef.current)
    return true
  }, [playbackNow, stopEngine])

  const pause = React.useCallback(() => {
    if (clockRef.current) {
      positionRef.current = Math.max(playbackNow(), clockRef.current.from)
    }
    stopEngine()
    setIsPlaying(false)
    setCurrentTime(positionRef.current)
  }, [playbackNow, stopEngine])

  const play = React.useCallback(
    (fromSeconds) => {
      const from = Number.isFinite(fromSeconds) ? fromSeconds : positionRef.current
      stopEngine()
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
      const ctx = ctxRef.current
      ctxRef.current = null
      if (ctx && ctx.state !== 'closed') ctx.close()
    },
    [stopEngine],
  )

  return { isPlaying, currentTime, play, pause, seek }
}
