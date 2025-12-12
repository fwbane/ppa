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
  const formatDate = React.useCallback((dateValue) => {
    if (!dateValue) return ''
    const date =
      dateValue instanceof Date
        ? dateValue
        : typeof dateValue === 'number'
          ? new Date(dateValue)
          : new Date(dateValue)

    if (Number.isNaN(date.getTime())) return ''

    return date.toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    })
  }, [])

  // Custom tooltip component
  const CustomTooltip = ({ active, payload, label }) => {
    if (active && payload && payload.length > 0) {
      const data = payload[0].payload
      const score = Number.isFinite(data[dataKey]) ? data[dataKey] : payload[0].value
      const dateLabel = data.formattedDate || formatDate(data.timestamp ?? label)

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
            {`Alignment Score: ${Number(score).toFixed(1)}`}
          </p>
        </div>
      )
    }
    return null
  }

  // Prepare data - ensure dates are properly formatted
  const chartData = React.useMemo(() => {
    return data
      .map((item) => {
        const rawDate = item.date
        const normalizedDate =
          rawDate instanceof Date
            ? rawDate
            : typeof rawDate === 'number'
              ? new Date(rawDate)
              : new Date(rawDate)

        const isValidDate = normalizedDate && !Number.isNaN(normalizedDate.getTime())

        return {
          ...item,
          timestamp: isValidDate ? normalizedDate.getTime() : null,
          formattedDate: isValidDate ? formatDate(normalizedDate) : '',
        }
      })
      .filter((item) => typeof item.timestamp === 'number')
      .sort((a, b) => a.timestamp - b.timestamp)
  }, [data, formatDate])

  const yDomain = React.useMemo(() => {
    if (!chartData.length) {
      return [0, 100]
    }
    const values = chartData
      .map((item) => Number(item[dataKey]))
      .filter((score) => Number.isFinite(score))
    if (!values.length) {
      return [0, 100]
    }
    const minScore = Math.min(...values)
    const maxScore = Math.max(...values)
    const range = maxScore - minScore
    const padding = range > 0 ? range * 0.1 : 1
    const lower = Math.max(0, minScore - padding)
    const upper = Math.min(100, maxScore + padding)
    return [lower, upper]
  }, [chartData, dataKey])

  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart
        data={chartData}
        margin={{ top: 5, right: 20, left: 10, bottom: 5 }}
      >
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis
          dataKey="timestamp"
          tickFormatter={formatDate}
          tick={{ fontSize: 12 }}
          type="number"
          scale="time"
          domain={['dataMin', 'dataMax']}
          height={60}
        />
        <YAxis
          domain={yDomain}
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

