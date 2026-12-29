import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Box, Paper, Typography, Button, Stack, CircularProgress, Alert, IconButton, FormControl, InputLabel, Select, MenuItem } from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import LaunchIcon from '@mui/icons-material/Launch'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import PianoRollPlot from './PianoRollPlot.jsx'
import GlobalMinimap from './GlobalMinimap.jsx'
import { getReference } from './api/client'
import { colorHistoricalReferenceNotes } from './colorModes.js'

const MS_PER_SECOND = 1000

// Every mode here has a matching field on HistoricalNoteAverage (see
// colorModes.js's HISTORICAL_MODE_HANDLERS) -- same 7 modes as the
// single-performance view (VIZ_MODE_OPTIONS in colorModes.js).
const COLOR_MODE_OPTIONS = [
  { value: 'overall', label: 'Trouble Spots (avg error)' },
  { value: 'pitch', label: 'Pitch / Wrong Notes' },
  { value: 'timing', label: 'Timing Accuracy' },
  { value: 'dynamics', label: 'Dynamic evenness' },
  { value: 'evenness', label: 'Tempo evenness' },
  { value: 'velocity', label: 'Note velocity' },
  { value: 'cluster', label: 'Cluster tracking (togetherness)' },
  { value: 'duration', label: 'Duration' },
]

// Controls only which metric the trend line chart plots -- the Historical
// Practice Details table below always shows every metric as its own fixed
// column, independent of this selection.
const TREND_METRIC_OPTIONS = [
  { value: 'accuracy_percent', label: 'Accuracy (%)', formatter: (v) => `${Number(v).toFixed(1)}%`, yMin: 0, yMax: 100 },
  { value: 'avg_timing_error_ms', label: 'Timing Error (ms)', formatter: (v) => `${Number(v).toFixed(1)}ms` },
  { value: 'alignment_cost', label: 'Alignment Cost', formatter: (v) => Number(v).toFixed(4) },
  { value: 'notes_per_second', label: 'Notes/s', formatter: (v) => Number(v).toFixed(2) },
  { value: 'avg_togetherness', label: 'Togetherness', formatter: (v) => Number(v).toFixed(3) },
  { value: 'avg_dynamic_jerkiness', label: 'Dynamic Unevenness (velocity)', formatter: (v) => (Number(v) * 127).toFixed(1) },
]

/**
 * ReferenceDetailsView component
 *
 * Displays historical practice data and the reference piece piano roll.
 * Route: /reference/:referenceId
 */
const ReferenceDetailsView = () => {
  const { referenceId } = useParams()
  const navigate = useNavigate()

  const [isLoading, setIsLoading] = React.useState(true)
  const [referenceData, setReferenceData] = React.useState(null)
  const [error, setError] = React.useState(null)
  const [colorMode, setColorMode] = React.useState('overall')
  const [trendMetric, setTrendMetric] = React.useState('accuracy_percent')
  const [timeWindow, setTimeWindow] = React.useState({ start: 0, end: 10 })
  const timeWindowInitialized = React.useRef(false)

  React.useEffect(() => {
    let cancelled = false
    if (!referenceId) {
      setIsLoading(false)
      setError('Reference ID is required')
      return
    }

    setIsLoading(true)
    setError(null)

    getReference(referenceId)
      .then((data) => {
        if (!cancelled) setReferenceData(data)
      })
      .catch((err) => {
        if (cancelled) return
        console.error('Error fetching reference data:', err)
        setError(err.message || 'Failed to load reference data')
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [referenceId])

  const historyRows = React.useMemo(
    () =>
      (referenceData?.performance_history || []).map((entry) => ({
        id: entry.segment_id,
        ...entry,
        date: entry.performed_at,
      })),
    [referenceData],
  )

  const trendConfig = React.useMemo(
    () => TREND_METRIC_OPTIONS.find((opt) => opt.value === trendMetric) || TREND_METRIC_OPTIONS[0],
    [trendMetric],
  )

  const coloredReferenceNotes = React.useMemo(() => {
    if (!referenceData?.notes) return []
    return colorHistoricalReferenceNotes({
      referenceNotes: referenceData.notes,
      historicalNoteAverages: referenceData.historical_note_averages || [],
      vizType: colorMode,
    }).map((note) => ({ ...note, start_time: note.start_time / MS_PER_SECOND, end_time: note.end_time / MS_PER_SECOND }))
  }, [referenceData, colorMode])

  const referenceDuration = React.useMemo(() => {
    if (coloredReferenceNotes.length === 0) return 10
    const endTimes = coloredReferenceNotes.map((n) => n.end_time ?? n.start_time ?? 0)
    return Math.max(...endTimes) + 1
  }, [coloredReferenceNotes])

  React.useEffect(() => {
    if (referenceDuration > 0 && !timeWindowInitialized.current) {
      setTimeWindow({ start: 0, end: referenceDuration })
      timeWindowInitialized.current = true
    }
  }, [referenceDuration])

  React.useEffect(() => {
    timeWindowInitialized.current = false
  }, [referenceId])

  const handleTimeWindowChange = React.useCallback((start, end) => {
    setTimeWindow({ start, end })
  }, [])

  const handleXRangeChange = React.useCallback((range) => {
    setTimeWindow({ start: range[0], end: range[1] })
  }, [])

  const historyColumns = React.useMemo(
    () => [
      {
        field: 'date',
        headerName: 'Date',
        flex: 1.1,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (!value) return ''
          return new Date(value).toLocaleDateString()
        },
      },
      {
        field: 'note_count',
        headerName: 'Notes',
        flex: 0.6,
        type: 'number',
        sortable: true,
      },
      {
        field: 'accuracy_percent',
        headerName: 'Accuracy (%)',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return value == null ? '' : `${value.toFixed(1)}%`
        },
      },
      {
        field: 'notes_per_second',
        headerName: 'Notes/s',
        flex: 0.7,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return value == null ? '' : value.toFixed(2)
        },
      },
      {
        field: 'alignment_cost',
        headerName: 'Alignment Cost',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return value == null ? '' : value.toFixed(4)
        },
      },
      {
        field: 'avg_timing_error_ms',
        headerName: 'Timing Err (ms)',
        flex: 1,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return value == null ? '' : Number(value).toFixed(1)
        },
      },
      {
        field: 'avg_togetherness',
        headerName: 'Togetherness',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return value == null ? '' : value.toFixed(3)
        },
      },
      {
        field: 'actions',
        headerName: 'Actions',
        flex: 0.5,
        sortable: false,
        renderCell: (params) => (
          <IconButton
            size="small"
            color="primary"
            aria-label="View take"
            onClick={() => navigate(`/sessions/${params.row.practice_id}/performances/${params.row.segment_id}`)}
          >
            <LaunchIcon fontSize="small" />
          </IconButton>
        ),
      },
    ],
    [navigate],
  )

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '400px' }}>
        <CircularProgress />
      </Box>
    )
  }

  if (error) {
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Alert severity="error">{error}</Alert>
      </Box>
    )
  }

  if (!referenceData) {
    return null
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Box>
          <Typography variant="h5" gutterBottom>
            {referenceData.title}
          </Typography>
          {referenceData.composer && (
            <Typography variant="body2" color="text.secondary">
              {referenceData.composer}
            </Typography>
          )}
        </Box>
      </Stack>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Reference Piece Visualization
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Colored by average error across all historical performances.
        </Typography>
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          justifyContent="space-between"
          alignItems={{ xs: 'flex-start', sm: 'center' }}
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Typography variant="subtitle1" color="text.secondary">
            Choose visualization focus
          </Typography>
          <FormControl size="small" sx={{ minWidth: 220 }}>
            <InputLabel>Visualization</InputLabel>
            <Select value={colorMode} label="Visualization" onChange={(e) => setColorMode(e.target.value)}>
              {COLOR_MODE_OPTIONS.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        </Stack>

        <Box sx={{ mb: 2 }}>
          <GlobalMinimap durationSec={referenceDuration} spans={[]} timeWindow={timeWindow} onTimeWindowChange={handleTimeWindowChange} />
        </Box>

        <Box sx={{ position: 'relative', width: '100%', height: 520 }}>
          <PianoRollPlot
            referenceNotes={coloredReferenceNotes}
            performanceNotes={[]}
            vizType={colorMode}
            mode="single"
            xRange={[timeWindow.start, timeWindow.end]}
            onXRangeChange={handleXRangeChange}
          />
        </Box>
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          justifyContent="space-between"
          alignItems={{ xs: 'flex-start', sm: 'center' }}
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Box>
            <Typography variant="h6" gutterBottom>
              Historical Practice Performance
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {trendConfig.label} over time for this reference piece
            </Typography>
          </Box>
          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel>Trend metric</InputLabel>
            <Select value={trendMetric} label="Trend metric" onChange={(e) => setTrendMetric(e.target.value)}>
              {TREND_METRIC_OPTIONS.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        </Stack>
        {historyRows.length > 0 ? (
          <HistoricalLineChart
            data={historyRows}
            dataKey={trendMetric}
            yAxisLabel={trendConfig.label}
            lineName={trendConfig.label}
            valueFormatter={trendConfig.formatter}
            yDomainMin={trendConfig.yMin ?? null}
            yDomainMax={trendConfig.yMax ?? null}
            color="#1976d2"
            height={300}
          />
        ) : (
          <Typography variant="body2" color="text.secondary">
            No historical data available.
          </Typography>
        )}
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Historical Practice Details
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Each row is one take (detected segment) of this reference.
        </Typography>
        {historyRows.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No historical practices available.
          </Typography>
        ) : (
          <Box sx={{ height: 420, width: '100%' }}>
            <DataGrid
              rows={historyRows}
              columns={historyColumns}
              disableRowSelectionOnClick
              sortingOrder={['asc', 'desc']}
              pageSizeOptions={[10, 25, 50]}
              initialState={{
                sorting: { sortModel: [{ field: 'date', sort: 'asc' }] },
                pagination: { paginationModel: { pageSize: 25 } },
              }}
            />
          </Box>
        )}
      </Paper>
    </Box>
  )
}

export default ReferenceDetailsView
