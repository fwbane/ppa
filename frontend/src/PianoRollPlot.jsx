import * as React from 'react'
import Plot from 'react-plotly.js'
import { buildPitchGuideShapes } from './pianoRollGuides.js'

/**
 * Dumb renderer: consumes backend-provided colors/text without computing logic.
 * Displays reference (top) and performance (bottom) in separate subplots with independent time ranges.
 * 
 * PERFORMANCE OPTIMIZED:
 * - Wrapped in React.memo to prevent unnecessary re-renders
 * - All props memoized
 * - Layout object memoized
 * 
 * @param {Object} props
 * @param {Array} props.referenceNotes - Array of reference notes
 * @param {Array} props.performanceNotes - Array of performance notes
 * @param {string} props.vizType - Visualization type (timing, pitch, dynamics, etc.)
 * @param {string} props.mode - Display mode: 'dual' (default) shows both subplots, 'single' shows only reference
 * @param {Array|null} props.xRange - External control of x-axis range [min, max] (optional)
 * @param {Function|null} props.onXRangeChange - Callback when x-axis range changes (optional)
 */
const COLOR_MAP = {
 "---": '#1919CD',
  "--": '#2D2DA5',
  "-": '#41417D',
  "0": '#555555',
  "+": "#7D4141",
  "++": "#A52D2D",
  "+++": '#CD1919',      
  missed: '#9e9e9e',
  additional: '#ffa726',
}


const PianoRollPlot = React.memo(({ 
  referenceNotes = [], 
  performanceNotes = [], 
  vizType = 'timing', 
  mode = 'dual',
  xRange = null,
  onXRangeChange = null,
}) => {
  const [refXRange, setRefXRange] = React.useState(null)
  const [perfXRange, setPerfXRange] = React.useState(null)
  const [refYRange, setRefYRange] = React.useState(null)
  const [sharedYRange, setSharedYRange] = React.useState(null)
  const [hoveredLink, setHoveredLink] = React.useState(null)

  const midiToNoteName = React.useCallback((midi) => {
    if (typeof midi !== 'number' || Number.isNaN(midi)) return ''
    const names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    const noteIndex = ((midi % 12) + 12) % 12
    const octave = Math.floor(midi / 12) - 1
    return `${names[noteIndex]}${octave}`
  }, [])

  const rangeForNotes = React.useCallback((notes) => {
    if (!notes || notes.length === 0) {
      return { xMin: 0, xMax: 1, yMin: 40, yMax: 80 }
    }
    const xStarts = notes.map((n) => n.start_time ?? 0)
    const xEnds = notes.map((n) => n.end_time ?? n.start_time ?? 0)
    const minStart = Math.min(...xStarts)
    const maxEnd = Math.max(...xEnds)
    const duration = Math.max(maxEnd - minStart, 0.01)
    const margin = Math.max(duration * 0.05, 0.25)
    const pitches = notes.map((n) => n.pitch ?? 0)
    return {
      xMin: minStart - margin,
      xMax: maxEnd + margin,
      yMin: Math.max(0, Math.min(...pitches) - 2),
      yMax: Math.min(127, Math.max(...pitches) + 2),
    }
  }, [])

  const refRange = React.useMemo(() => rangeForNotes(referenceNotes), [rangeForNotes, referenceNotes])
  const perfRange = React.useMemo(() => rangeForNotes(performanceNotes), [rangeForNotes, performanceNotes])

  // Initialize ranges when data first arrives or when external xRange changes
  React.useEffect(() => {
    if (xRange) {
      // Use external xRange if provided
      setRefXRange(xRange)
    } else if (refXRange === null) {
      // Initialize from data if not set
      setRefXRange([refRange.xMin, refRange.xMax])
    }
    
    if (perfXRange === null) {
      setPerfXRange([perfRange.xMin, perfRange.xMax])
    }
    if (mode === 'single') {
      if (refYRange === null) {
        setRefYRange([refRange.yMin, refRange.yMax])
      }
    } else if (sharedYRange === null) {
      setSharedYRange([
        Math.min(refRange.yMin, perfRange.yMin),
        Math.max(refRange.yMax, perfRange.yMax),
      ])
    }
  }, [refRange.xMin, refRange.xMax, perfRange.xMin, perfRange.xMax, refRange.yMin, refRange.yMax, perfRange.yMin, perfRange.yMax, refXRange, perfXRange, refYRange, sharedYRange, xRange, mode])

  React.useEffect(() => {
    setHoveredLink(null)
  }, [referenceNotes, performanceNotes, mode, vizType])

  const calculateRefRangeFromPerf = React.useCallback((pMin, pMax) => {
    const visiblePerfNotes = performanceNotes.filter((n) =>
      (n.start_time >= pMin && n.start_time <= pMax) ||
      (n.end_time >= pMin && n.end_time <= pMax) ||
      (n.start_time <= pMin && n.end_time >= pMax)
    )

    const refTimes = visiblePerfNotes
      .filter((n) => n.ref_start_time !== null && n.ref_start_time !== undefined)
      .flatMap((n) => [n.ref_start_time, n.ref_end_time])

    if (refTimes.length > 0) {
      const min = Math.min(...refTimes)
      const max = Math.max(...refTimes)
      const margin = (max - min) * 0.05
      return [min - margin, max + margin]
    }
    return null
  }, [performanceNotes])

  const calculatePerfRangeFromRef = React.useCallback((rMin, rMax) => {
    const visiblePerfNotes = performanceNotes.filter((n) =>
      n.ref_start_time !== null && n.ref_start_time !== undefined && (
        (n.ref_start_time >= rMin && n.ref_start_time <= rMax) ||
        (n.ref_end_time >= rMin && n.ref_end_time <= rMax) ||
        (n.ref_start_time <= rMin && n.ref_end_time >= rMax)
      )
    )

    const perfTimes = visiblePerfNotes.flatMap((n) => [n.start_time, n.end_time])

    if (perfTimes.length > 0) {
      const min = Math.min(...perfTimes)
      const max = Math.max(...perfTimes)
      const margin = (max - min) * 0.05
      return [min - margin, max + margin]
    }
    return null
  }, [performanceNotes])

  // Throttle relayout events to reduce updates
  const handleRelayoutThrottled = React.useRef(null)
  
  const handleRelayout = React.useCallback((event) => {
    // Clear existing timeout
    if (handleRelayoutThrottled.current) {
      clearTimeout(handleRelayoutThrottled.current)
    }
    
    // Throttle to 16ms (60fps)
    handleRelayoutThrottled.current = setTimeout(() => {
      const hasX1Range = event['xaxis.range[0]'] !== undefined
      const hasX2Range = event['xaxis2.range[0]'] !== undefined
      const hasY1Range = event['yaxis.range[0]'] !== undefined
      const hasY2Range = event['yaxis2.range[0]'] !== undefined
      const hasXAutorange = Boolean(event['xaxis.autorange'] || event['xaxis2.autorange'])
      const hasYAutorange = Boolean(event['yaxis.autorange'] || event['yaxis2.autorange'])

      if (hasX1Range) {
        const newRange = [event['xaxis.range[0]'], event['xaxis.range[1]']]
        setRefXRange(newRange)
        onXRangeChange?.(newRange)
        
        const newPerfRange = calculatePerfRangeFromRef(event['xaxis.range[0]'], event['xaxis.range[1]'])
        if (newPerfRange) {
          setPerfXRange(newPerfRange)
        }
      }

      if (hasX2Range) {
        setPerfXRange([event['xaxis2.range[0]'], event['xaxis2.range[1]']])
        const newRefRange = calculateRefRangeFromPerf(event['xaxis2.range[0]'], event['xaxis2.range[1]'])
        if (newRefRange) {
          setRefXRange(newRefRange)
          onXRangeChange?.(newRefRange)
        }
      }

      if (hasY1Range) {
        if (mode === 'single') {
          setRefYRange([event['yaxis.range[0]'], event['yaxis.range[1]']])
        } else {
          setSharedYRange([event['yaxis.range[0]'], event['yaxis.range[1]']])
        }
      }

      if (hasY2Range) {
        if (mode !== 'single') {
          setSharedYRange([event['yaxis2.range[0]'], event['yaxis2.range[1]']])
        }
      }

      if (hasXAutorange) {
        setRefXRange([refRange.xMin, refRange.xMax])
        setPerfXRange([perfRange.xMin, perfRange.xMax])
        onXRangeChange?.([refRange.xMin, refRange.xMax])
      }

      if (hasYAutorange) {
        if (mode === 'single') {
          setRefYRange([refRange.yMin, refRange.yMax])
        } else {
          setSharedYRange([
            Math.min(refRange.yMin, perfRange.yMin),
            Math.max(refRange.yMax, perfRange.yMax),
          ])
        }
      }
    }, 16)
  }, [calculatePerfRangeFromRef, calculateRefRangeFromPerf, refRange, perfRange, onXRangeChange, mode])

  const buildHoveredOpacity = React.useCallback(
    (notes, noteKind) => {
      const defaultOpacities = notes.map((n) => n.opacity ?? 1)
      if (!hoveredLink) return defaultOpacities

      const dimmed = 0.2

      // Cluster tracking (togetherness) mode: when the hovered note is part
      // of a chord cluster, only its cluster-mates (in *either* subplot)
      // stay lit -- everything else dims, including unrelated notes in the
      // same subplot as the hovered note. This is the "gray out
      // non-cluster-mates" view, and only applies in cluster tracking mode.
      if (vizType === 'cluster' && hoveredLink.clusterId != null) {
        return notes.map((note) => (
          note.cluster_id === hoveredLink.clusterId
            ? (note.opacity ?? 1)
            : Math.max(0.05, (note.opacity ?? 1) * dimmed)
        ))
      }

      // No cluster context: fall back to the original single-pair
      // highlight -- keep the hovered subplot at full intensity, only dim
      // the opposite one except for the matched ref/perf note.
      return notes.map((note, idx) => {
        // Only reference notes fall back to their position; an extra
        // performance note (ref_note_index null) links to no reference note.
        const noteRefIndex = noteKind === 'ref' ? (note.ref_note_index ?? idx) : note.ref_note_index

        if (
          (hoveredLink.source === 'ref' && noteKind === 'ref') ||
          (hoveredLink.source === 'perf' && noteKind === 'perf')
        ) {
          return note.opacity ?? 1
        }

        const highlighted = hoveredLink.refNoteIndex != null && noteRefIndex === hoveredLink.refNoteIndex
        if (highlighted) return 1
        return Math.max(0.05, (note.opacity ?? 1) * dimmed)
      })
    },
    [hoveredLink, vizType],
  )

  const traceFromNotes = React.useCallback((notes, noteKind, name, xaxis, yaxis) => {
    if (!notes || notes.length === 0) {
      return null
    }

    const starts = notes.map((n) => n.start_time ?? 0)
    const ends = notes.map((n) => n.end_time ?? n.start_time ?? 0)
    const widths = ends.map((end, idx) => Math.max(0.001, end - starts[idx]))

    return {
      type: 'bar',
      orientation: 'h',
      base: starts,
      x: widths,
      y: notes.map((n) => (n.pitch ?? 0) + 0.5),
      customdata: notes.map((note, idx) => ([
        noteKind === 'ref' ? (note.ref_note_index ?? idx) : (note.ref_note_index ?? null),
        note.perf_note_index ?? idx,
      ])),
      width: 1,
      marker: {
        color: notes.map((n) => n.color ?? '#bdbdbd'),
        opacity: buildHoveredOpacity(notes, noteKind),
        line: { width: 0 },
      },
      hovertext: notes.map((n) => n.hover_text ?? ''),
      hovertemplate:
        '%{hovertext}<br>Start: %{base:.2f}s<br>End: %{x:.2f}s <extra></extra>',
      name,
      xaxis,
      yaxis,
      showlegend: false,
    }
  }, [buildHoveredOpacity])

  const traces = React.useMemo(() => {
    const refTrace = traceFromNotes(referenceNotes, 'ref', 'Reference', 'x', 'y')
    if (mode === 'single') {
      return [refTrace].filter(Boolean)
    }
    const perfTrace = traceFromNotes(performanceNotes, 'perf', 'Performance', 'x2', 'y2')
    return [refTrace, perfTrace].filter(Boolean)
  }, [performanceNotes, referenceNotes, traceFromNotes, mode])

  const handleHover = React.useCallback((event) => {
    const point = event?.points?.[0]
    if (!point) return

    const traceCount = mode === 'single' ? 1 : 2
    if (point.curveNumber >= traceCount) return

    const pointIndex = Number(point.pointNumber ?? point.pointIndex)
    if (!Number.isFinite(pointIndex) || pointIndex < 0) return
    const roundedIndex = Math.round(pointIndex)

    const customRefIndex = Array.isArray(point.customdata) ? point.customdata[0] : null
    const customPerfIndex = Array.isArray(point.customdata) ? point.customdata[1] : null
    const resolvedRefIndex =
      customRefIndex != null ? Number(customRefIndex) : roundedIndex
    const resolvedPerfIndex =
      customPerfIndex != null ? Number(customPerfIndex) : roundedIndex

    if (point.curveNumber === 0) {
      const hoveredRef = referenceNotes[roundedIndex]
      if (!hoveredRef) return
      setHoveredLink({
        source: 'ref',
        refNoteIndex: Number.isFinite(resolvedRefIndex)
          ? resolvedRefIndex
          : (hoveredRef.ref_note_index ?? roundedIndex),
        perfNoteIndex: null,
        clusterId: hoveredRef.cluster_id ?? null,
      })
      return
    }

    if (point.curveNumber === 1) {
      const hoveredPerf = performanceNotes[roundedIndex]
      if (!hoveredPerf) return
      setHoveredLink({
        source: 'perf',
        // No positional fallback here: an extra note has no reference partner.
        refNoteIndex: customRefIndex != null && Number.isFinite(Number(customRefIndex))
          ? Number(customRefIndex)
          : (hoveredPerf.ref_note_index ?? null),
        perfNoteIndex: Number.isFinite(resolvedPerfIndex)
          ? resolvedPerfIndex
          : (hoveredPerf.perf_note_index ?? roundedIndex),
        clusterId: hoveredPerf.cluster_id ?? null,
      })
    }
  }, [mode, performanceNotes, referenceNotes])

  const handleUnhover = React.useCallback(() => {
    setHoveredLink(null)
  }, [])

  const visibleRefRange = React.useMemo(() => ({
    xMin: refXRange?.[0] ?? refRange.xMin,
    xMax: refXRange?.[1] ?? refRange.xMax,
    yMin: mode === 'single' ? (refYRange?.[0] ?? refRange.yMin) : (sharedYRange?.[0] ?? Math.min(refRange.yMin, perfRange.yMin)),
    yMax: mode === 'single' ? (refYRange?.[1] ?? refRange.yMax) : (sharedYRange?.[1] ?? Math.max(refRange.yMax, perfRange.yMax)),
  }), [refRange, perfRange, refXRange, refYRange, sharedYRange, mode])

  const visiblePerfRange = React.useMemo(() => ({
    xMin: perfXRange?.[0] ?? perfRange.xMin,
    xMax: perfXRange?.[1] ?? perfRange.xMax,
    yMin: mode === 'single' ? (refYRange?.[0] ?? perfRange.yMin) : (sharedYRange?.[0] ?? Math.min(refRange.yMin, perfRange.yMin)),
    yMax: mode === 'single' ? (refYRange?.[1] ?? perfRange.yMax) : (sharedYRange?.[1] ?? Math.max(refRange.yMax, perfRange.yMax)),
  }), [perfRange, refRange, perfXRange, refYRange, sharedYRange, mode])

  const shapes = React.useMemo(() => (
    mode === 'single'
      ? buildPitchGuideShapes({ range: visibleRefRange, xref: 'x', yref: 'y' })
      : [
          ...buildPitchGuideShapes({ range: visibleRefRange, xref: 'x', yref: 'y' }),
          ...buildPitchGuideShapes({ range: visiblePerfRange, xref: 'x2', yref: 'y2' }),
        ]
  ), [visibleRefRange, visiblePerfRange, mode])

  const buildTicks = React.useCallback((range) => {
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
  }, [midiToNoteName])

  const refTicks = React.useMemo(() => buildTicks(visibleRefRange), [buildTicks, visibleRefRange])
  const perfTicks = React.useMemo(() => buildTicks(visiblePerfRange), [buildTicks, visiblePerfRange])

  const legendTraces = React.useMemo(() => {
    const base = [
      { name: 'Missed Note', color: COLOR_MAP.missed },
      { name: 'Additional Note', color: COLOR_MAP.additional },
    ]

    const modeItems = {
      // Dynamics still carries only a magnitude from the new backend (no
      // "direction" concept -- dev's own legend never had one for this mode
      // either, see PianoRollPlot.jsx on dev), so its legend describes
      // severity, not direction. Pitch and evenness are signed, and (unlike
      // timing/duration/cluster below) keep all 3 severity tiers per
      // direction rather than collapsing to just the two extremes -- "how
      // fast" matters as much as "which way" for both.
      pitch: [
        { name: '4+ semitones too low', color: COLOR_MAP['---'] },
        { name: '2-3 semitones too low', color: COLOR_MAP['--'] },
        { name: '1 semitone too low', color: COLOR_MAP['-'] },
        { name: 'Correct Note', color: COLOR_MAP['0'] },
        { name: '1 semitone too high', color: COLOR_MAP['+'] },
        { name: '2-3 semitones too high', color: COLOR_MAP['++'] },
        { name: '4+ semitones too high', color: COLOR_MAP['+++'] },
      ],
      timing: [
        { name: 'Early', color: COLOR_MAP['---'] },
        { name: 'On Time', color: COLOR_MAP['0'] },
        { name: 'Late', color: COLOR_MAP['+++'] },
      ],
      dynamics: [
        { name: 'Smooth', color: COLOR_MAP['0'] },
        { name: 'Somewhat Jerky', color: COLOR_MAP['++'] },
        { name: 'Jerky', color: COLOR_MAP['+++'] },
      ],
      evenness: [
        { name: 'Slowing rapidly', color: COLOR_MAP['---'] },
        { name: 'Slowing moderately', color: COLOR_MAP['--'] },
        { name: 'Slowing slightly', color: COLOR_MAP['-'] },
        { name: 'Steady Tempo', color: COLOR_MAP['0'] },
        { name: 'Accelerating slightly', color: COLOR_MAP['+'] },
        { name: 'Accelerating moderately', color: COLOR_MAP['++'] },
        { name: 'Accelerating rapidly', color: COLOR_MAP['+++'] },
      ],
      velocity: [
        { name: 'pp', color: COLOR_MAP['---'] },
        { name: 'mf', color: COLOR_MAP['0'] },
        { name: 'ff', color: COLOR_MAP['+++'] },
      ],
      cluster: [
        { name: 'Early', color: COLOR_MAP['---'] },
        { name: 'On Time', color: COLOR_MAP['0'] },
        { name: 'Late', color: COLOR_MAP['+++'] },
      ],
      duration: [
        { name: 'Too Short', color: COLOR_MAP['---'] },
        { name: 'Correct', color: COLOR_MAP['0'] },
        { name: 'Too Long', color: COLOR_MAP['+++'] },
      ],
    }[vizType] || []

    return [...modeItems, ...base].map(item => ({
      x: [null],
      y: [null],
      type: 'bar',
      name: item.name,
      marker: { color: item.color },
      showlegend: true,
    }))
  }, [vizType])

  const layout = React.useMemo(() => {
    if (mode === 'single') {
      return {
        autosize: true,
        margin: { l: 60, r: 20, t: 30, b: 60 },
        title: 'Reference Piece',
        xaxis: { title: 'Time (s)', range: refXRange || [refRange.xMin, refRange.xMax] },
        yaxis: {
          title: 'Note',
          range: visibleRefRange.yMin <= visibleRefRange.yMax ? [visibleRefRange.yMin, visibleRefRange.yMax] : [refRange.yMin, refRange.yMax],
          tickmode: 'array',
          tickvals: refTicks.vals,
          ticktext: refTicks.texts,
        },
        hovermode: 'closest',
        legend: { orientation: 'h', y: -0.2 },
        paper_bgcolor: '#ffffff',
        plot_bgcolor: '#ffffff',
        shapes,
      }
    }
    
    // Dual mode layout
    return {
      autosize: true,
      margin: { l: 60, r: 20, t: 30, b: 60 },
      title: 'Performance Analysis',
      grid: { rows: 2, columns: 1, pattern: 'independent' },
      xaxis: { title: 'Time (s)', range: refXRange || [refRange.xMin, refRange.xMax] },
      yaxis: {
        title: 'Note',
        range: [visibleRefRange.yMin, visibleRefRange.yMax],
        tickmode: 'array',
        tickvals: refTicks.vals,
        ticktext: refTicks.texts,
      },
      xaxis2: { title: 'Time (s)', range: perfXRange || [perfRange.xMin, perfRange.xMax] },
      yaxis2: {
        title: 'Note',
        range: [visiblePerfRange.yMin, visiblePerfRange.yMax],
        tickmode: 'array',
        tickvals: perfTicks.vals,
        ticktext: perfTicks.texts,
      },
      annotations: [
        {
          text: 'Reference',
          xref: 'paper',
          yref: 'paper',
          x: 0,
          y: 1.05,
          showarrow: false,
          font: { size: 14, fontWeight: 'bold' },
        },
        {
          text: 'Performance',
          xref: 'paper',
          yref: 'paper',
          x: 0,
          y: 0.45,
          showarrow: false,
          font: { size: 14, fontWeight: 'bold' },
        },
      ],
      hovermode: 'closest',
      legend: { orientation: 'h', y: -0.2 },
      paper_bgcolor: '#ffffff',
      plot_bgcolor: '#ffffff',
      shapes,
    }
  }, [mode, refXRange, refRange, refTicks, perfXRange, perfRange, perfTicks, shapes, visibleRefRange, visiblePerfRange])

  // Memoize config
  const config = React.useMemo(() => ({ displaylogo: false, responsive: true }), [])

  // Memoize style
  const plotStyle = React.useMemo(() => ({ width: '100%', height: '100%' }), [])

  // Memoize combined data array
  const plotData = React.useMemo(() => [...traces, ...legendTraces], [traces, legendTraces])

  return (
    <Plot
      data={plotData}
      onRelayout={handleRelayout}
      onHover={handleHover}
      onUnhover={handleUnhover}
      layout={layout}
      config={config}
      style={plotStyle}
      useResizeHandler
    />
  )
})

PianoRollPlot.displayName = 'PianoRollPlot'

export default PianoRollPlot


