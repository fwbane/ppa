import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Box, Paper, Typography, Button, Stack, CircularProgress, Alert, IconButton, FormControl, InputLabel, Select, MenuItem } from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import LaunchIcon from '@mui/icons-material/Launch'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import PianoRollPlot from './PianoRollPlot.jsx'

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
      historicalData.map((entry) => ({
        id: entry.span_id || `${entry.session_id}-${entry.span_index}`,
        ...entry,
      })),
    [historicalData],
  )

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
        flex: 1,
      },
      {
        field: 'alignment_score',
        headerName: 'Alignment Score',
        flex: 1,
        valueFormatter: (params) => formatNumber(params?.value, 1),
      },
      {
        field: 'dtw_cost',
        headerName: 'DTW Cost',
        flex: 1,
        valueFormatter: (params) => formatNumber(params?.value, 2),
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
          Alignment scores over time for this reference piece
        </Typography>
        {historicalData.length > 0 ? (
          <HistoricalLineChart
            data={historicalData}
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

