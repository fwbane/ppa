import * as React from 'react'
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from 'recharts'

/**
 * HistoricalLineChart component
 *
 * Displays a line graph showing alignment scores over time.
 *
 * Props:
 * - data: Array<{
 *     date: string | Date,  // Date in ISO string format or Date object
 *     alignment_score: number  // Score between 0 and 100
 *   }>
 * - dataKey?: string - Key for the data series (default: 'alignment_score')
 * - color?: string - Color of the line (default: '#1976d2')
 * - height?: number - Chart height in pixels (default: 300)
 */
const HistoricalLineChart = ({
  data = [],
  dataKey = 'alignment_score',
  color = '#1976d2',
  height = 300,
}) => {
  // Format date for display
  const formatDate = (dateValue) => {
    if (!dateValue) return ''
    const date = typeof dateValue === 'string' ? new Date(dateValue) : dateValue
    if (isNaN(date.getTime())) return dateValue.toString()

    // Format as MM/DD/YYYY or use a more readable format
    return date.toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    })
  }

  // Custom tooltip component
  const CustomTooltip = ({ active, payload, label }) => {
    if (active && payload && payload.length > 0) {
      const data = payload[0].payload
      const score = data[dataKey] ?? payload[0].value

      return (
        <div
          style={{
            backgroundColor: 'white',
            border: '1px solid #ccc',
            borderRadius: '4px',
            padding: '8px 12px',
            boxShadow: '0 2px 4px rgba(0,0,0,0.1)',
          }}
        >
          <p style={{ margin: '0 0 4px 0', fontWeight: 'bold' }}>
            {formatDate(label)}
          </p>
          <p style={{ margin: 0, color: color }}>
            {`Alignment Score: ${score.toFixed(1)}`}
          </p>
        </div>
      )
    }
    return null
  }

  // Prepare data - ensure dates are properly formatted
  const chartData = React.useMemo(() => {
    return data.map((item) => ({
      ...item,
      // Ensure date is in a format Recharts can handle
      date:
        item.date instanceof Date
          ? item.date.toISOString()
          : typeof item.date === 'string'
            ? item.date
            : item.date,
    }))
  }, [data])

  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart
        data={chartData}
        margin={{ top: 5, right: 20, left: 10, bottom: 5 }}
      >
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis
          dataKey="date"
          tickFormatter={formatDate}
          tick={{ fontSize: 12 }}
          angle={-45}
          textAnchor="end"
          height={60}
        />
        <YAxis
          domain={[0, 100]}
          label={{
            value: 'Alignment Score',
            angle: -90,
            position: 'insideLeft',
            style: { textAnchor: 'middle' },
          }}
          tick={{ fontSize: 12 }}
        />
        <Tooltip content={<CustomTooltip />} />
        <Legend />
        <Line
          type="monotone"
          dataKey={dataKey}
          stroke={color}
          strokeWidth={2}
          dot={{ r: 4 }}
          activeDot={{ r: 6 }}
          name="Alignment Score"
        />
      </LineChart>
    </ResponsiveContainer>
  )
}

export default HistoricalLineChart

