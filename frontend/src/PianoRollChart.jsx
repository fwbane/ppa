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
 *     time_end?: number;          // optional end time for domain calculation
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
  // Calculate X-axis domain from notes (first note start_time to last note end_time + margin)
  const xAxisDomain = React.useMemo(() => {
    if (!notes || notes.length === 0) {
      return ['dataMin', 'dataMax']
    }

    // Find minimum start_time (first note)
    const minStartTime = Math.min(...notes.map(n => n.time_start || 0))
    
    // Find maximum end_time (last note end), or fallback to max start_time if end_time not available
    const maxEndTime = Math.max(
      ...notes.map(n => (n.time_end !== undefined ? n.time_end : n.time_start || 0))
    )

    // Add a small margin (5% of the total duration, with a minimum of 0.5 seconds)
    const duration = maxEndTime - minStartTime
    const margin = Math.max(duration * 0.05, 0.5)

    return [minStartTime - margin, maxEndTime + margin]
  }, [notes])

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
          domain={xAxisDomain}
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
          content={({ active, payload }) => {
            if (!active || !payload || payload.length === 0) {
              return null
            }
            
            const data = payload[0].payload
            const timeValue = data.x
            const pitchValue = data.y
            const errorCategory = data.error_category
            
            return (
              <div
                style={{
                  backgroundColor: 'white',
                  border: '1px solid #ccc',
                  borderRadius: '4px',
                  padding: '8px',
                  boxShadow: '0 2px 4px rgba(0,0,0,0.1)',
                }}
              >
                <p style={{ margin: '4px 0' }}>
                  <strong>Time:</strong> {timeValue?.toFixed(2)}s
                </p>
                <p style={{ margin: '4px 0' }}>
                  <strong>Pitch:</strong> {midiToNoteName(pitchValue)}
                </p>
                <p style={{ margin: '4px 0' }}>
                  <strong>Error Category:</strong> {errorCategory || 'N/A'}
                </p>
              </div>
            )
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


