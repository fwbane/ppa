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

const HistoricalTooltip = ({
  active,
  payload,
  label,
  dataKey,
  color,
  lineName,
  formatDate,
  formatValue,
}) => {
  if (active && payload && payload.length > 0) {
    const point = payload[0].payload
    const value = Number.isFinite(point[dataKey]) ? point[dataKey] : payload[0].value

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
        <p style={{ margin: '0 0 4px 0', fontWeight: 'bold' }}>{formatDate(label)}</p>
        <p style={{ margin: 0, color: color }}>{`${lineName}: ${formatValue(value)}`}</p>
      </div>
    )
  }
  return null
}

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
 * - yAxisLabel?: string - Label for the Y axis (default: 'Alignment Score')
 * - lineName?: string - Name for the line in legend and tooltip (default: 'Alignment Score')
 * - valueFormatter?: function - Custom formatter for values in tooltip (default: toFixed(1))
 * - yDomainMin?: number - Minimum Y domain value (default: auto-calculated)
 * - yDomainMax?: number - Maximum Y domain value (default: auto-calculated)
 * - yPaddingFraction?: number - Fractional padding added above/below min/max (default: 0.15)
 */
const HistoricalLineChart = ({
  data = [],
  dataKey = 'alignment_score',
  color = '#1976d2',
  height = 300,
  yAxisLabel = 'Alignment Score',
  lineName = 'Alignment Score',
  valueFormatter = null,
  yDomainMin = null,
  yDomainMax = null,
  yPaddingFraction = 0.15,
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

  // Default value formatter
  const defaultFormatter = React.useCallback((value) => {
    return Number(value).toFixed(1)
  }, [])

  const formatValue = valueFormatter || defaultFormatter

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

  // Multiple rows (e.g. several takes within one practice) can share the
  // exact same timestamp -- recharts' auto tick generation emits duplicate
  // React keys in that case (two ticks at the same value/position). Passing
  // an explicit, de-duplicated tick list sidesteps that.
  const xTicks = React.useMemo(() => {
    const unique = Array.from(new Set(chartData.map((item) => item.timestamp)))
    return unique.sort((a, b) => a - b)
  }, [chartData])

  const yDomain = React.useMemo(() => {
    if (!chartData.length) {
      return yDomainMin !== null && yDomainMax !== null
        ? [yDomainMin, yDomainMax]
        : [0, 100]
    }
    const values = chartData
      .filter((item) => item[dataKey] != null)
      .map((item) => Number(item[dataKey]))
      .filter((score) => Number.isFinite(score))
    if (!values.length) {
      return yDomainMin !== null && yDomainMax !== null
        ? [yDomainMin, yDomainMax]
        : [0, 100]
    }
    const minScore = Math.min(...values)
    const maxScore = Math.max(...values)
    const range = maxScore - minScore
    const frac = Number.isFinite(yPaddingFraction) ? Math.max(0, yPaddingFraction) : 0.15

    // For flat/near-flat series, pad relative to magnitude (not a fixed "1"),
    // otherwise tiny-valued metrics (e.g. timing error ~0.02s) get a huge-looking axis.
    let padding = range > 0 ? range * frac : Math.abs(minScore) * frac

    // If values are exactly 0 (or extremely close), provide a small absolute pad.
    if (!Number.isFinite(padding) || padding === 0) {
      padding = 0.001
    }

    const lowerRaw = yDomainMin !== null ? yDomainMin : minScore - padding
    const upperRaw = yDomainMax !== null ? yDomainMax : maxScore + padding

    const lower = Number.isFinite(lowerRaw) ? lowerRaw : 0
    const upper = Number.isFinite(upperRaw) ? upperRaw : 1

    // Ensure valid ordering even if caller provides inverted bounds.
    return lower <= upper ? [lower, upper] : [upper, lower]
  }, [chartData, dataKey, yDomainMin, yDomainMax, yPaddingFraction])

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
          ticks={xTicks}
          height={60}
        />
        <YAxis
          domain={yDomain}
          label={{
            value: yAxisLabel,
            angle: -90,
            position: 'insideLeft',
            style: { textAnchor: 'middle' },
          }}
          tick={{ fontSize: 12 }}
          tickFormatter={(v) => formatValue(Number(v))}
        />
        <Tooltip
          content={
            <HistoricalTooltip
              dataKey={dataKey}
              color={color}
              lineName={lineName}
              formatDate={formatDate}
              formatValue={formatValue}
            />
          }
        />
        <Legend />
        <Line
          type="monotone"
          dataKey={dataKey}
          stroke={color}
          strokeWidth={2}
          dot={{ r: 4 }}
          activeDot={{ r: 6 }}
          name={lineName}
        />
      </LineChart>
    </ResponsiveContainer>
  )
}

export default HistoricalLineChart

