import * as React from 'react'
import Plot from 'react-plotly.js'

/**
 * Interactive piano roll using Plotly.
 *
 * Props:
 * - notes: Array<{
 *     time_start: number
 *     time_end?: number
 *     pitch: number
 *     status?: 'correct' | 'extra' | 'missed'
 *     error_category?: 'very_late' | 'late_3' | 'late_1' | 'neutral' | 'early_1' | 'early_3' | 'very_early'
 *   }>
 * - currentTime: number // X-coordinate for the vertical reference line
 * - height: number // optional height in px (default 320)
 */
const PianoRollChart = ({ notes, currentTime = 0, height = 320 }) => {
  const COLOR_MAP = React.useMemo(
    () => ({
      // Gradient: early (blue) -> neutral (black) -> late (red)
      very_early: '#003f5c',
      early_3: '#2f4b7c',
      early_1: '#665191',
      neutral: '#000000',
      late_1: '#a05195',
      late_3: '#d45087',
      very_late: '#f95d6a',
      "---": '#003f5c',
      "--": '#2f4b7c',
      "-": '#665191',
      "0": '#000000',
      "+": '#a05195',
      "++": '#d45087',
      "+++": '#f95d6a',      
      missed: '#7f7f7f',
      additional: '#ffa600',
      unaligned: '#c0c0c0',
    }),
    [],
  )

  const midiToNoteName = React.useCallback((midi) => {
    if (typeof midi !== 'number' || Number.isNaN(midi)) return ''
    const names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    const noteIndex = ((midi % 12) + 12) % 12
    const octave = Math.floor(midi / 12) - 1
    return `${names[noteIndex]}${octave}`
  }, [])

  const domain = React.useMemo(() => {
    if (!notes || notes.length === 0) {
      return { xMin: 0, xMax: 1, yMin: 48, yMax: 72 }
    }

    const xStarts = notes.map((n) => n.time_start ?? 0)
    const xEnds = notes.map((n) => (n.time_end !== undefined ? n.time_end : n.time_start ?? 0))
    const pitches = notes.map((n) => n.pitch ?? 0)

    const minStart = Math.min(...xStarts)
    const maxEnd = Math.max(...xEnds)
    const duration = Math.max(maxEnd - minStart, 0.01)
    const margin = Math.max(duration * 0.05, 0.5)

    const minPitch = Math.max(0, Math.min(...pitches) - 2)
    const maxPitch = Math.min(127, Math.max(...pitches) + 2)

    return {
      xMin: minStart - margin,
      xMax: maxEnd + margin,
      yMin: minPitch,
      yMax: maxPitch,
    }
  }, [notes])

  const traces = React.useMemo(() => {
    if (!notes || notes.length === 0) return []

    const buckets = new Map()
    notes.forEach((note, idx) => {
      const status = note.status || 'correct'
      const category =
        status === 'extra'
          ? 'additional'
          : status === 'missed'
            ? 'missed'
            : note.error_category || '0'

      if (!buckets.has(category)) {
        buckets.set(category, {
          x: [],
          y: [],
          text: [],
          customdata: [],
        })
      }

      const bucket = buckets.get(category)
      bucket.x.push(note.time_start ?? 0)
      bucket.y.push(note.pitch ?? 0)
      bucket.text.push(midiToNoteName(note.pitch))
      bucket.customdata.push({
        status,
        error: note.error_category || '0',
        timeEnd: note.time_end ?? null,
      })
    })

    return Array.from(buckets.entries()).map(([category, bucket]) => ({
      type: 'scattergl',
      mode: 'markers',
      x: bucket.x,
      y: bucket.y,
      customdata: bucket.customdata,
      text: bucket.text,
      name: category.replace('_', ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
      marker: {
        size: 8,
        color: COLOR_MAP[category] || COLOR_MAP.unaligned,
        line: { width: 1, color: 'rgba(0,0,0,0.25)' },
      },
      hovertemplate:
        'Time: %{x:.2f}s<br>' +
        'Pitch: %{text}<br>' +
        'Status: %{customdata.status}<br>' +
        'Error: %{customdata.error}<extra></extra>',
    }))
  }, [COLOR_MAP, midiToNoteName, notes])

  const verticalLine = Number.isFinite(currentTime)
    ? [
        {
          type: 'line',
          x0: currentTime,
          x1: currentTime,
          y0: domain.yMin,
          y1: domain.yMax,
          line: { color: '#ff4136', width: 2, dash: 'dash' },
        },
      ]
    : []

  const pitchTicks = React.useMemo(() => {
    const ticks = []
    const start = Math.max(0, Math.floor(domain.yMin / 12) * 12)
    const end = Math.min(127, Math.ceil(domain.yMax / 12) * 12)
    for (let p = start; p <= end; p += 12) {
      ticks.push(p)
    }
    return ticks
  }, [domain.yMax, domain.yMin])

  return (
    <Plot
      data={traces}
      layout={{
        height,
        margin: { l: 60, r: 20, t: 20, b: 60 },
        xaxis: {
          title: 'Time (s)',
          range: [domain.xMin, domain.xMax],
          zeroline: false,
        },
        yaxis: {
          title: 'MIDI Pitch',
          range: [domain.yMin, domain.yMax],
          tickmode: 'linear',
          dtick: 12,
          tickvals: pitchTicks,
          ticktext: pitchTicks.map(midiToNoteName),
        },
        shapes: verticalLine,
        hovermode: 'closest',
        legend: { orientation: 'h', y: -0.2 },
        paper_bgcolor: '#ffffff',
        plot_bgcolor: '#ffffff',
      }}
      config={{
        displaylogo: false,
        responsive: true,
        modeBarButtonsToRemove: ['select2d', 'lasso2d'],
      }}
      style={{ width: '100%', height: '100%' }}
      useResizeHandler
    />
  )
}

export default PianoRollChart


