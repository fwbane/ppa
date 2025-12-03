import * as React from 'react'
import {
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from 'recharts'

/**
 * PianoRollChart
 *
 * Props:
 * - notes: Array<{
 *     time_start: number;        // seconds or beats
 *     pitch: number;             // MIDI note number
 *     status: 'correct' | 'extra' | 'missed';
 *     error_category?:           // for correct notes only
 *       | 'very_late'
 *       | 'late_3'
 *       | 'late_1'
 *       | 'very_early'
 *       | 'early_3'
 *       | 'early_1';
 *   }>
 * - currentTime: number (default: 0) // X-coordinate for the vertical reference line
 */
const PianoRollChart = ({ notes, currentTime = 0 }) => {
  // Map incoming notes to the data format Recharts expects
  const data = React.useMemo(
    () =>
      (notes || []).map((n, index) => ({
        id: index,
        x: n.time_start,
        y: n.pitch,
        status: n.status || 'correct',
        error_category: n.error_category || null,
      })),
    [notes],
  )

  // MIDI note number -> note name (e.g., 60 -> C4)
  const midiToNoteName = (midi) => {
    if (typeof midi !== 'number' || Number.isNaN(midi)) return ''
    const names = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
    const noteIndex = ((midi % 12) + 12) % 12
    const octave = Math.floor(midi / 12) - 1
    return `${names[noteIndex]}${octave}`
  }

  // Color mapping based on status + error_category
  const getColor = (status, errorCategory) => {
    if (status === 'extra') {
      return '#ff9800' // Orange
    }
    if (status === 'missed') {
      return '#b0b0b0' // Gray (or #9e9e9e or #808080?)
    }

    // status === 'correct' (or default)
    switch (errorCategory) {
      case 'very_late':
        return '#8B0000' // dark red
      case 'late_3':
        return '#FF0000' // red
      case 'late_1':
        return '#FF9999' // slightly red
      case 'very_early':
        return '#00008B' // dark blue
      case 'early_3':
        return '#0000FF' // blue
      case 'early_1':
        return '#9999FF' // slightly blue
      default:
        return '#000000' // default correct: black
    }
  }

  return (
    <ResponsiveContainer width="100%" height={300}>
      <ScatterChart
        margin={{
          top: 20,
          right: 20,
          bottom: 20,
          left: 20,
        }}
      >
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis
          type="number"
          dataKey="x"
          name="Time"
          unit="s"
          tick={{ fontSize: 12 }}
        />
        <YAxis
          type="number"
          dataKey="y"
          name="Pitch"
          tick={{ fontSize: 12 }}
          domain={['dataMin - 1', 'dataMax + 1']}
          tickFormatter={midiToNoteName}
        />
        <ReferenceLine
          x={currentTime}
          stroke="#ff0000"
          strokeWidth={2}
          strokeDasharray="5 5"
        />
        <Tooltip
          cursor={{ strokeDasharray: '3 3' }}
          formatter={(value, name, props) => {
            if (name === 'x') return [value, 'Time']
            if (name === 'y') return [midiToNoteName(value), 'Pitch']
            if (name === 'status') return [value, 'Status']
            if (name === 'error_category') return [value, 'Error Category']
            return [value, name]
          }}
        />
        <Scatter
          name="Notes"
          data={data}
          fillOpacity={0.9}
          shape={(props) => {
            const { cx, cy, payload } = props
            const color = getColor(payload.status, payload.error_category)
            // Simple circular "note head"; swap to <rect> if you prefer rectangles
            return <circle cx={cx} cy={cy} r={4} fill={color} />
          }}
        />
      </ScatterChart>
    </ResponsiveContainer>
  )
}

export default PianoRollChart


