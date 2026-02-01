import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Box, Paper, Typography, Button, Stack, CircularProgress, Alert, IconButton, FormControl, InputLabel, Select, MenuItem } from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import LaunchIcon from '@mui/icons-material/Launch'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import PianoRollPlot from './PianoRollPlot.jsx'
import GlobalMinimap from './GlobalMinimap.jsx'

/**
 * ReferenceDetailsView component
 *
 * Displays historical practice data and the reference piece piano roll.
 * Fetches real data from the API for a single reference piece.
 *
 * Route: /reference/:referenceId
 */
const ReferenceDetailsView = () => {
  const { referenceId } = useParams()
  const navigate = useNavigate()

  const [isLoading, setIsLoading] = React.useState(true)
  const [referenceData, setReferenceData] = React.useState(null)
  const [historicalData, setHistoricalData] = React.useState([])
  const [error, setError] = React.useState(null)
  const [vizType, setVizType] = React.useState('timing')
  const [vizData, setVizData] = React.useState(null)
  const [vizLoading, setVizLoading] = React.useState(false)
  const [vizError, setVizError] = React.useState(null)
  const [timeWindow, setTimeWindow] = React.useState({ start: 0, end: 10 })
  const timeWindowInitialized = React.useRef(false)

  // Fetch reference data and historical practice data from API
  React.useEffect(() => {
    const fetchData = async () => {
      if (!referenceId) {
        setIsLoading(false)
        setError('Reference ID is required')
        return
      }

      setIsLoading(true)
      setError(null)

      try {
        // Fetch reference data with notes
        const refResponse = await fetch(`/api/v1/references/${referenceId}`)
        if (!refResponse.ok) {
          if (refResponse.status === 404) {
            setError('Reference not found')
            setIsLoading(false)
            return
          }
          throw new Error(`Failed to fetch reference: ${refResponse.statusText}`)
        }
        const refData = await refResponse.json()
        setReferenceData(refData)

        // Fetch historical practice data
        const historyResponse = await fetch(`/api/v1/references/${referenceId}/history`)
        if (!historyResponse.ok) {
          // If history fails, just log it but don't fail the whole page
          console.warn('Failed to fetch historical data:', historyResponse.statusText)
          setHistoricalData([])
        } else {
          const historyData = await historyResponse.json()
          setHistoricalData(historyData)
        }
      } catch (err) {
        console.error('Error fetching reference data:', err)
        setError(err.message || 'Failed to load reference data')
      } finally {
        setIsLoading(false)
      }
    }

    fetchData()
  }, [referenceId])

  const historyRows = React.useMemo(
    () =>
      historicalData.map((entry) => {
        const results = entry.analysis_results || {}
        return {
          id: entry.span_id || `${entry.session_id}-${entry.span_index}`,
          ...entry,
          numNotes: results.num_notes || 0,
          accuracy: results.percent_right_notes || 0,
          notesPerSecond: results.notes_per_second || 0,
          normalizedDtwCost: results.normalized_dtw_cost || 0,
          meanTimingError: results.average_onset_error || 0,
          togethernessScore: results.togetherness_score || 0,
          dynamicJerkiness: results.avg_absolute_dynamic_jerkiness || 0,
          tempoEvenness: results.avg_absolute_tempo_evenness || 0,
        }
      }),
    [historicalData],
  )

  // Configuration for historical chart based on visualization type
  const chartConfig = React.useMemo(() => {
    const configs = {
      pitch: {
        dataKey: 'accuracy',
        label: 'Accuracy (%)',
        name: 'Accuracy',
        formatter: (value) => `${Number(value).toFixed(1)}%`,
        yMin: 0,
        yMax: 100,
      },
      timing: {
        dataKey: 'meanTimingError',
        label: 'Timing Error (ms)',
        name: 'Timing Error',
        formatter: (value) => `${(Number(value) * 1000).toFixed(1)}ms`,
        yMin: null,
        yMax: null,
      },
      dynamics: {
        dataKey: 'dynamicJerkiness',
        label: 'Dynamic Jerkiness',
        name: 'Dynamic Jerkiness',
        formatter: (value) => Number(value).toFixed(3),
        yMin: null,
        yMax: null,
      },
      evenness: {
        dataKey: 'notesPerSecond',
        label: 'Notes per Second',
        name: 'Notes/s',
        formatter: (value) => Number(value).toFixed(2),
        yMin: null,
        yMax: null,
      },
      velocity: {
        dataKey: 'normalizedDtwCost',
        label: 'Normalized DTW Cost',
        name: 'Norm. Cost',
        formatter: (value) => Number(value).toFixed(4),
        yMin: null,
        yMax: null,
      },
      cluster: {
        dataKey: 'togethernessScore',
        label: 'Togetherness Score',
        name: 'Togetherness',
        formatter: (value) => Number(value).toFixed(3),
        yMin: null,
        yMax: null,
      },
      duration: {
        dataKey: 'normalizedDtwCost',
        label: 'Normalized DTW Cost',
        name: 'Norm. Cost',
        formatter: (value) => Number(value).toFixed(4),
        yMin: null,
        yMax: null,
      },
    }
    return configs[vizType] || configs.timing
  }, [vizType])

  React.useEffect(() => {
    if (!referenceId) return
    const controller = new AbortController()
    setVizLoading(true)
    setVizError(null)
    setVizData(null)

    const fetchViz = async () => {
      try {
        const response = await fetch(
          `/api/v1/references/${referenceId}/visualization?type=${vizType}`,
          { signal: controller.signal },
        )
        if (!response.ok) {
          throw new Error(`Failed to fetch visualization: ${response.statusText}`)
        }
        const data = await response.json()
        setVizData(data)
      } catch (err) {
        if (err.name === 'AbortError') return
        console.error('Error fetching reference visualization:', err)
        setVizError(err.message || 'Failed to load visualization')
      } finally {
        setVizLoading(false)
      }
    }

    fetchViz()

    return () => controller.abort()
  }, [referenceId, vizType])

  // Calculate duration from reference notes
  const referenceDuration = React.useMemo(() => {
    if (!vizData?.reference_notes || vizData.reference_notes.length === 0) {
      return 10 // default fallback
    }
    const endTimes = vizData.reference_notes.map(n => n.end_time ?? n.start_time ?? 0)
    const maxTime = Math.max(...endTimes)
    return maxTime + 1 // Add small buffer
  }, [vizData])

  // Initialize time window when duration is calculated (only once)
  React.useEffect(() => {
    if (referenceDuration > 0 && !timeWindowInitialized.current) {
      setTimeWindow({ start: 0, end: referenceDuration })
      timeWindowInitialized.current = true
    }
  }, [referenceDuration])

  // Reset initialization flag when referenceId changes
  React.useEffect(() => {
    timeWindowInitialized.current = false
  }, [referenceId])

  const handleTimeWindowChange = React.useCallback((start, end) => {
    setTimeWindow({ start, end })
  }, [])

  const handleXRangeChange = React.useCallback((range) => {
    setTimeWindow({ start: range[0], end: range[1] })
  }, [])

  const formatNumber = React.useCallback((value, decimals = 1) => {
    if (!Number.isFinite(value)) {
      return 'N/A'
    }
    return Number(value).toFixed(decimals)
  }, [])

  const historyColumns = React.useMemo(
    () => [
      {
        field: 'date',
        headerName: 'Date',
        flex: 1.2,
      },
      {
        field: 'numNotes',
        headerName: 'Notes',
        flex: 0.6,
        type: 'number',
        sortable: true,
      },
      {
        field: 'accuracy',
        headerName: 'Accuracy (%)',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return `${value.toFixed(1)}%`
        },
      },
      {
        field: 'notesPerSecond',
        headerName: 'Notes/s',
        flex: 0.7,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return value.toFixed(2)
        },
      },
      {
        field: 'normalizedDtwCost',
        headerName: 'Norm. Cost',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return value.toFixed(4)
        },
      },
      {
        field: 'meanTimingError',
        headerName: 'Timing Err (ms)',
        flex: 1,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return (Number(value) * 1000).toFixed(1)
        },
      },
      {
        field: 'togethernessScore',
        headerName: 'Togetherness',
        flex: 0.9,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return value.toFixed(3)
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
            aria-label="View performance"
            onClick={() =>
              navigate(
                `/sessions/${params.row.session_id}/performances/${params.row.span_index}`,
              )
            }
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
      <Box
        sx={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          minHeight: '400px',
        }}
      >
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
        <Alert severity="error">
          {error}
        </Alert>
      </Box>
    )
  }

  if (!referenceData) {
    return null // Will show loading spinner
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header */}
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

      {/* Reference Piano Roll Chart Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Reference Piece Visualization
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Aggregated view across all performances (min-max normalized per performance)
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
            <Select
              value={vizType}
              label="Visualization"
              onChange={(e) => setVizType(e.target.value)}
            >
              <MenuItem value="pitch">Pitch / Wrong Notes</MenuItem>
              <MenuItem value="timing">Timing Accuracy</MenuItem>
              <MenuItem value="dynamics">Dynamic evenness</MenuItem>
              <MenuItem value="evenness">Tempo evenness</MenuItem>
              <MenuItem value="velocity">Note velocity</MenuItem>
              <MenuItem value="cluster">Cluster tracking</MenuItem>
              <MenuItem value="duration">Duration</MenuItem>
            </Select>
          </FormControl>
        </Stack>

        {vizError && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {vizError}
          </Alert>
        )}

        {/* Minimap for navigation */}
        {vizData && (
          <Box sx={{ mb: 2 }}>
            <GlobalMinimap
              durationSec={referenceDuration}
              spans={[]}
              timeWindow={timeWindow}
              onTimeWindowChange={handleTimeWindowChange}
            />
          </Box>
        )}

        <Box sx={{ position: 'relative', width: '100%', height: 520 }}>
          {vizLoading && (
            <Box
              sx={{
                position: 'absolute',
                top: 0,
                left: 0,
                right: 0,
                bottom: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                bgcolor: 'rgba(255,255,255,0.5)',
                zIndex: 10,
                borderRadius: 1,
              }}
            >
              <Stack direction="row" spacing={1} alignItems="center">
                <CircularProgress size={24} />
                <Typography variant="body2" color="text.secondary">
                  Updating visualization...
                </Typography>
              </Stack>
            </Box>
          )}

          {vizData ? (
            <PianoRollPlot
              referenceNotes={vizData.reference_notes || []}
              performanceNotes={[]}
              currentTime={0}
              vizType={vizType}
              mode="single"
              xRange={[timeWindow.start, timeWindow.end]}
              onXRangeChange={handleXRangeChange}
            />
          ) : (
            !vizLoading && (
              <Typography variant="body2" color="text.secondary">
                No visualization available yet.
              </Typography>
            )
          )}
        </Box>
      </Paper>
      
      {/* Historical Line Chart Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Historical Practice Performance
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {chartConfig.label} over time for this reference piece
        </Typography>
        {historicalData.length > 0 ? (
          <HistoricalLineChart
            data={historyRows}
            dataKey={chartConfig.dataKey}
            yAxisLabel={chartConfig.label}
            lineName={chartConfig.name}
            valueFormatter={chartConfig.formatter}
            yDomainMin={chartConfig.yMin}
            yDomainMax={chartConfig.yMax}
            color="#1976d2"
            height={300}
          />
        ) : (
          <Typography variant="body2" color="text.secondary">
            No historical data available.
          </Typography>
        )}
      </Paper>

      {/* Historical data table */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Historical Practice Details
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          View alignment scores, DTW costs, and jump directly to each session.
        </Typography>
        {historyRows.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No historical spans available.
          </Typography>
        ) : (
          <Box sx={{ height: 420, width: '100%' }}>
            <DataGrid
              rows={historyRows}
              columns={historyColumns}
              disableRowSelectionOnClick
              sortingOrder={['asc', 'desc']}
              initialState={{
                sorting: {
                  sortModel: [{ field: 'date', sort: 'asc' }],
                },
              }}
              pageSize={5}
              rowsPerPageOptions={[5, 10]}
            />
          </Box>
        )}
      </Paper>


    </Box>
  )
}

export default ReferenceDetailsView

