import * as React from 'react'
import Plot from 'react-plotly.js'

/**
 * Dumb renderer: consumes backend-provided colors/text without computing logic.
 * Displays reference (top) and performance (bottom) in separate subplots with independent time ranges.
 */
const PianoRollPlot = ({ referenceNotes = [], performanceNotes = [], currentTime = null }) => {
  const traceFromNotes = React.useCallback((notes, name, xaxis, yaxis) => {
    if (!notes || notes.length === 0) {
      return null
    }

    return {
      x: notes.map((n) => n.start_time ?? 0),
      y: notes.map((n) => n.pitch ?? 0),
      mode: 'markers',
      type: 'scattergl',
      marker: {
        color: notes.map((n) => n.color ?? '#bdbdbd'),
        opacity: notes.map((n) => n.opacity ?? 1),
        size: 10,
      },
      text: notes.map((n) => n.hover_text ?? ''),
      hovertemplate: '%{text}<br>Time: %{x:.2f}s<br>Pitch: %{y}<extra></extra>',
      name,
      xaxis,
      yaxis,
    }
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

  const traces = React.useMemo(() => {
    const refTrace = traceFromNotes(referenceNotes, 'Reference', 'x', 'y')
    const perfTrace = traceFromNotes(performanceNotes, 'Performance', 'x2', 'y2')
    return [refTrace, perfTrace].filter(Boolean)
  }, [performanceNotes, referenceNotes, traceFromNotes])

  const shapes = React.useMemo(() => {
    if (!Number.isFinite(currentTime)) return []
    return [
      {
        type: 'line',
        x0: currentTime,
        x1: currentTime,
        y0: refRange.yMin,
        y1: refRange.yMax,
        xref: 'x',
        yref: 'y',
        line: { color: '#ff4136', width: 2, dash: 'dash' },
      },
      {
        type: 'line',
        x0: currentTime,
        x1: currentTime,
        y0: perfRange.yMin,
        y1: perfRange.yMax,
        xref: 'x2',
        yref: 'y2',
        line: { color: '#ff4136', width: 2, dash: 'dash' },
      },
    ]
  }, [currentTime, perfRange.yMax, perfRange.yMin, refRange.yMax, refRange.yMin])

  return (
    <Plot
      data={traces}
      layout={{
        height: 640,
        margin: { l: 60, r: 20, t: 30, b: 60 },
        title: 'Performance Analysis',
        grid: { rows: 2, columns: 1, pattern: 'independent' },
        xaxis: { title: 'Time (s)', range: [refRange.xMin, refRange.xMax] },
        yaxis: { title: 'Pitch (MIDI)', range: [refRange.yMin, refRange.yMax] },
        xaxis2: { title: 'Time (s)', range: [perfRange.xMin, perfRange.xMax] },
        yaxis2: { title: 'Pitch (MIDI)', range: [perfRange.yMin, perfRange.yMax] },
        hovermode: 'closest',
        legend: { orientation: 'h', y: -0.2 },
        paper_bgcolor: '#ffffff',
        plot_bgcolor: '#ffffff',
        shapes,
      }}
      config={{ displaylogo: false, responsive: true }}
      style={{ width: '100%', height: '100%' }}
      useResizeHandler
    />
  )
}

export default PianoRollPlot

