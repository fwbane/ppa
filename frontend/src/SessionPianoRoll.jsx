import * as React from 'react'
import Plot from 'react-plotly.js'

/**
 * SessionPianoRoll: Full-session performance piano roll with WebGL rendering.
 * 
 * Key interactions:
 * - Default: pan/zoom (drag, scroll, etc.)
 * - Shift+drag: horizontal range selection
 * 
 * PERFORMANCE OPTIMIZED:
 * - Memoized to prevent unnecessary re-renders
 * - Uses React.memo and useMemo extensively
 * - Minimizes Plotly updates
 */
const SessionPianoRoll = React.memo(({ sessionNotes = [], xRange, onXRangeChange, onRangeSelected }) => {
  const [shiftPressed, setShiftPressed] = React.useState(false)

  // Track shift key state
  React.useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Shift') setShiftPressed(true)
    }
    const handleKeyUp = (e) => {
      if (e.key === 'Shift') setShiftPressed(false)
    }
    window.addEventListener('keydown', handleKeyDown)
    window.addEventListener('keyup', handleKeyUp)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('keyup', handleKeyUp)
    }
  }, [])

  const midiToNoteName = React.useCallback((midi) => {
    if (typeof midi !== 'number' || Number.isNaN(midi)) return ''
    const names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    const noteIndex = ((midi % 12) + 12) % 12
    const octave = Math.floor(midi / 12) - 1
    return `${names[noteIndex]}${octave}`
  }, [])

  const sessionRange = React.useMemo(() => {
    if (!sessionNotes || sessionNotes.length === 0) {
      return { xMin: 0, xMax: 1, yMin: 40, yMax: 80 }
    }
    const xStarts = sessionNotes.map((n) => n.start_time ?? n.time_start ?? 0)
    const xEnds = sessionNotes.map((n) => n.end_time ?? n.time_end ?? n.start_time ?? 0)
    const minStart = Math.min(...xStarts)
    const maxEnd = Math.max(...xEnds)
    const duration = Math.max(maxEnd - minStart, 0.01)
    const margin = Math.max(duration * 0.05, 0.25)
    const pitches = sessionNotes.map((n) => n.pitch ?? 0)
    return {
      xMin: minStart - margin,
      xMax: maxEnd + margin,
      yMin: Math.max(0, Math.min(...pitches) - 2),
      yMax: Math.min(127, Math.max(...pitches) + 2),
    }
  }, [sessionNotes])

  // Throttle relayout events to reduce updates
  const handleRelayoutThrottled = React.useRef(null)
  
  const handleRelayout = React.useCallback(
    (event) => {
      // Clear existing timeout
      if (handleRelayoutThrottled.current) {
        clearTimeout(handleRelayoutThrottled.current)
      }
      
      // Throttle to 16ms (60fps)
      handleRelayoutThrottled.current = setTimeout(() => {
        if (event?.['xaxis.range[0]'] !== undefined) {
          onXRangeChange?.([event['xaxis.range[0]'], event['xaxis.range[1]']])
        } else if (event?.['xaxis.autorange']) {
          onXRangeChange?.([sessionRange.xMin, sessionRange.xMax])
        }
      }, 16)
    },
    [onXRangeChange, sessionRange],
  )

  const handleSelected = React.useCallback(
    (event) => {
      if (!shiftPressed) return
      const xr = event?.range?.x
      if (xr && xr.length === 2) {
        const s = Math.min(xr[0], xr[1])
        const e = Math.max(xr[0], xr[1])
        onRangeSelected?.({ start: s, end: e })
      }
    },
    [shiftPressed, onRangeSelected],
  )

  const traceFromSessionNotes = React.useCallback((notes) => {
    if (!notes || notes.length === 0) return null

    // Represent each note as a 2-point horizontal line segment in a single scattergl trace.
    // Use null separators to break segments.
    const x = []
    const y = []
    const text = []

    for (const n of notes) {
      const st = n.start_time ?? n.time_start ?? 0
      const et = n.end_time ?? n.time_end ?? st
      const p = n.pitch ?? 0
      x.push(st, et, null)
      y.push(p, p, null)
      text.push(`Pitch ${p}`, `Pitch ${p}`, null)
    }

    return {
      type: 'scattergl',
      mode: 'lines',
      x,
      y,
      text,
      hovertemplate: 'Time: %{x:.2f}s<br>Pitch: %{y}<extra></extra>',
      line: { color: '#555555', width: 2 },
      showlegend: false,
    }
  }, [])

  const buildKeyShapes = React.useCallback((range) => {
    const shapes = []
    const blackSet = new Set([1, 3, 6, 8, 10]) // C#, D#, F#, G#, A#
    const startPitch = Math.floor(range.yMin)
    const endPitch = Math.ceil(range.yMax)
    
    // Limit number of shapes to prevent performance issues
    const maxShapes = 50
    const pitchCount = endPitch - startPitch + 1
    const step = pitchCount > maxShapes ? Math.ceil(pitchCount / maxShapes) : 1
    
    for (let p = startPitch; p <= endPitch; p += step) {
      const isBlack = blackSet.has(((p % 12) + 12) % 12)
      shapes.push({
        type: 'rect',
        xref: 'x',
        yref: 'y',
        x0: range.xMin,
        x1: range.xMax,
        y0: p,
        y1: p + step,
        fillcolor: isBlack ? '#d4d4dd' : '#f8f4e6',
        line: { width: 0 },
        opacity: 0.35,
        layer: 'below',
      })
    }
    return shapes
  }, [])

  const buildTicks = React.useCallback(
    (range) => {
      const start = Math.max(0, Math.floor(range.yMin))
      const end = Math.min(127, Math.ceil(range.yMax))
      const vals = []
      const texts = []
      for (let p = start; p <= end; p += 1) {
        const noteClass = ((p % 12) + 12) % 12
        // Show only C and G to reduce clutter
        if (noteClass === 0 || noteClass === 7) {
          vals.push(p + 0.5)
          texts.push(midiToNoteName(p))
        }
      }
      return { vals, texts }
    },
    [midiToNoteName],
  )

  const traces = React.useMemo(() => {
    const sessionTrace = traceFromSessionNotes(sessionNotes)
    return [sessionTrace].filter(Boolean)
  }, [sessionNotes, traceFromSessionNotes])

  const shapes = React.useMemo(() => buildKeyShapes(sessionRange), [buildKeyShapes, sessionRange])

  const sessionTicks = React.useMemo(() => buildTicks(sessionRange), [buildTicks, sessionRange])

  // Memoize layout to prevent unnecessary Plotly updates
  const layout = React.useMemo(() => ({
    autosize: true,
    margin: { l: 60, r: 20, t: 30, b: 60 },
    title: shiftPressed ? 'Session Piano Roll (Shift+Drag to Select)' : 'Session Piano Roll',
    dragmode: shiftPressed ? 'select' : 'pan',
    selectdirection: 'h',
    xaxis: {
      title: 'Time (s)',
      range: xRange || [sessionRange.xMin, sessionRange.xMax],
    },
    yaxis: {
      title: 'MIDI Pitch',
      range: [sessionRange.yMin, sessionRange.yMax],
      tickmode: 'array',
      tickvals: sessionTicks.vals,
      ticktext: sessionTicks.texts,
    },
    hovermode: 'closest',
    paper_bgcolor: '#ffffff',
    plot_bgcolor: '#ffffff',
    shapes,
  }), [shiftPressed, xRange, sessionRange, sessionTicks, shapes])

  // Memoize config
  const config = React.useMemo(() => ({ displaylogo: false, responsive: true }), [])

  // Memoize style
  const plotStyle = React.useMemo(() => ({ width: '100%', height: '100%' }), [])

  return (
    <Plot
      data={traces}
      onRelayout={handleRelayout}
      onSelected={handleSelected}
      layout={layout}
      config={config}
      style={plotStyle}
      useResizeHandler
    />
  )
})

SessionPianoRoll.displayName = 'SessionPianoRoll'

export default SessionPianoRoll

