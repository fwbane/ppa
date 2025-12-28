import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Alert,
  CircularProgress,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
} from '@mui/material'
import AudioPlayer from './AudioPlayer.jsx'
import PianoRollPlot from './PianoRollPlot.jsx'

const ANALYSIS_MODES = [
  { value: 'timing', label: 'Timing' },
  { value: 'duration', label: 'Duration' },
  { value: 'dynamics', label: 'Dynamics' },
  { value: 'evenness', label: 'Evenness' },
  { value: 'overall', label: 'Overall' },
]

const Sparkline = ({ values, color = '#1976d2' }) => {
  if (!values || values.length === 0) {
    return (
      <Typography variant="caption" color="text.secondary">
        No data
      </Typography>
    )
  }

  const limited = values.slice(0, 30)
  const maxVal = Math.max(...limited.map((v) => Math.abs(v))) || 1

  return (
    <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: 0.5, height: 40 }}>
      {limited.map((v, idx) => {
        const height = Math.max(4, (Math.abs(v) / maxVal) * 40)
        return (
          <Box
            key={idx}
            sx={{
              width: 4,
              height,
              borderRadius: 1,
              bgcolor: color,
              opacity: 0.85,
            }}
          />
        )
      })}
    </Box>
  )
}

const formatMs = (val) => {
  if (!Number.isFinite(Number(val))) return 'N/A'
  return `${Number(val).toFixed(1)} ms`
}

const formatScore = (val, decimals = 2) => {
  if (!Number.isFinite(Number(val))) return 'N/A'
  return Number(val).toFixed(decimals)
}

const PerformanceDetailPage = () => {
  const { sessionId, performanceId } = useParams()
  const navigate = useNavigate()
  const numericSessionId = Number(sessionId)

  const [sessionData, setSessionData] = React.useState(null)
  const [performanceData, setPerformanceData] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [error, setError] = React.useState(null)
  const [analysisMode, setAnalysisMode] = React.useState('overall')
  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)
  const [vizType, setVizType] = React.useState('timing')
  const [vizData, setVizData] = React.useState(null)
  const [vizLoading, setVizLoading] = React.useState(false)
  const [vizError, setVizError] = React.useState(null)

  // Fetch session and performance data
  React.useEffect(() => {
    const fetchPerformance = async () => {
      if (!sessionId || performanceId === undefined || Number.isNaN(numericSessionId)) {
        navigate('/')
        return
      }

      setIsLoading(true)
      setError(null)

      try {
        const response = await fetch(`/api/v1/sessions/${numericSessionId}`)

        if (!response.ok) {
          throw new Error(`Failed to fetch session: ${response.statusText}`)
        }

        const data = await response.json()
        setSessionData(data)

        // Get the specific performance/span
        const perfIndex = parseInt(performanceId)
        if (data.spans && Array.isArray(data.spans) && perfIndex < data.spans.length) {
          const span = data.spans[perfIndex]
          setPerformanceData(span)
        } else {
          throw new Error(`Performance ${performanceId} not found`)
        }
      } catch (err) {
        console.error('Error fetching performance:', err)
        setError(err.message || 'Failed to load performance')
      } finally {
        setIsLoading(false)
      }
    }

    fetchPerformance()
  }, [sessionId, performanceId, navigate])

  // Fetch backend-driven visualization data when selection changes
  React.useEffect(() => {
    const perfIndex = Number(performanceId)
    if (Number.isNaN(numericSessionId) || Number.isNaN(perfIndex)) return

    setVizLoading(true)
    setVizError(null)

    const controller = new AbortController()

    const fetchVisualization = async () => {
      try {
        const response = await fetch(
          `/api/sessions/${numericSessionId}/performances/${perfIndex}/visualization?type=${vizType}`,
          { signal: controller.signal },
        )

        if (!response.ok) {
          throw new Error(`Failed to fetch visualization: ${response.statusText}`)
        }

        const data = await response.json()
        setVizData(data)
      } catch (err) {
        if (err.name === 'AbortError') return
        console.error('Error fetching visualization:', err)
        setVizError(err.message || 'Failed to load visualization')
      } finally {
        setVizLoading(false)
      }
    }

    fetchVisualization()

    return () => controller.abort()
  }, [numericSessionId, performanceId, vizType])

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
        <CircularProgress />
        <Typography variant="body1" color="text.secondary" sx={{ ml: 2 }}>
          Loading performance...
        </Typography>
      </Box>
    )
  }

  if (error) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error}</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  if (!performanceData) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="warning">Performance not found</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  const performanceTitle = performanceData.ref_title || `Reference ${performanceData.ref_id}`
  const sessionFilename = sessionData?.filename || 'Unknown'
  const analysisResults = performanceData.analysis_results || {}
  const timingAnalysis = analysisResults.timing || {}
  const dynamicsAnalysis = analysisResults.dynamics || {}
  const timingOffsets = (timingAnalysis.series || []).map((s) => s.offset_ms)
  const dynamicsCurvature = (dynamicsAnalysis.series || []).map((s) => s.abs_second_derivative)

  const renderAnalysisDetail = () => {
    if (!analysisResults || Object.keys(analysisResults).length === 0) {
      return (
        <Typography variant="body2" color="text.secondary">
          Analysis not available for this performance yet.
        </Typography>
      )
    }

    const timingSummary = timingAnalysis.summary || {}

    switch (analysisMode) {
      case 'timing':
        return (
          <Stack spacing={1}>
            <Typography variant="body2">Mean abs offset: {formatMs(timingSummary.mean_abs_ms)}</Typography>
            <Typography variant="body2">Median abs offset: {formatMs(timingSummary.median_abs_ms)}</Typography>
            <Typography variant="body2">Max abs offset: {formatMs(timingSummary.max_abs_ms)}</Typography>
            <Typography variant="body2">
              Early / On-time / Late: {timingSummary.early_count || 0} / {timingSummary.on_time_count || 0} /{' '}
              {timingSummary.late_count || 0}
            </Typography>
            <Sparkline values={timingOffsets} color="#1976d2" />
          </Stack>
        )
      case 'dynamics':
        return (
          <Stack spacing={1}>
            <Typography variant="body2">Jerkiness: {formatScore(dynamicsAnalysis?.jerkiness_score)}</Typography>
            <Typography variant="body2">
              Normalized:{' '}
              {formatScore(
                dynamicsAnalysis?.normalized_jerkiness !== null && dynamicsAnalysis?.normalized_jerkiness !== undefined
                  ? dynamicsAnalysis.normalized_jerkiness * 100
                  : null,
                1,
              )}
              %
            </Typography>
            <Sparkline values={dynamicsCurvature} color="#9c27b0" />
          </Stack>
        )
      case 'evenness':
        return (
          <Typography variant="body2" color="text.secondary">
            Evenness analysis placeholder — coming soon.
          </Typography>
        )
      case 'duration':
        return (
          <Typography variant="body2" color="text.secondary">
            Duration-specific analysis not implemented yet; showing timing overview above.
          </Typography>
        )
      default:
        return (
          <Stack spacing={1}>
            <Typography variant="body2">DTW Cost: {formatScore(analysisResults.dtw_cost)}</Typography>
            <Typography variant="body2">Matched: {analysisResults.matched_count || 0}</Typography>
            <Typography variant="body2">Missed: {analysisResults.missed_count || 0}</Typography>
            <Typography variant="body2">Additional: {analysisResults.additional_count || 0}</Typography>
          </Stack>
        )
    }
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header */}
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
        <Typography variant="h5">
          Performance: {performanceTitle}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Session: {sessionFilename}
        </Typography>
      </Stack>

      {/* Analysis Mode Selector + Metrics */}
      {/* Performance Piano Roll */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          justifyContent="space-between"
          alignItems={{ xs: 'flex-start', sm: 'center' }}
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Typography variant="h6">
            Performance Visualization
          </Typography>
          <FormControl size="small" sx={{ minWidth: 200 }}>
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

        {vizLoading ? (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <CircularProgress size={24} />
            <Typography variant="body2" color="text.secondary">
              Loading visualization...
            </Typography>
          </Box>
        ) : vizData ? (
          <PianoRollPlot
            referenceNotes={vizData.reference_notes || []}
            performanceNotes={vizData.performance_notes || []}
            currentTime={currentTime}
          />
        ) : (
          <Typography variant="body2" color="text.secondary">
            No visualization available yet.
          </Typography>
        )}
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack spacing={2}>
          <FormControl fullWidth>
            <InputLabel>Analysis Mode</InputLabel>
            <Select
              value={analysisMode}
              label="Analysis Mode"
              onChange={(e) => setAnalysisMode(e.target.value)}
            >
              {ANALYSIS_MODES.map((mode) => (
                <MenuItem key={mode.value} value={mode.value}>
                  {mode.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>

          <Stack direction="row" spacing={2} flexWrap="wrap">
            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                DTW Cost
              </Typography>
              <Typography variant="h6">{formatScore(analysisResults?.dtw_cost)}</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Timing (mean abs)
              </Typography>
              <Typography variant="h6">{formatMs(timingAnalysis?.summary?.mean_abs_ms)}</Typography>
              <Sparkline values={timingOffsets} color="#1976d2" />
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Dynamics (jerkiness)
              </Typography>
              <Typography variant="h6">
                {formatScore(
                  dynamicsAnalysis?.normalized_jerkiness !== null && dynamicsAnalysis?.normalized_jerkiness !== undefined
                    ? dynamicsAnalysis.normalized_jerkiness * 100
                    : null,
                  1,
                )}
                %
              </Typography>
              <Sparkline values={dynamicsCurvature} color="#9c27b0" />
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px', opacity: 0.6 }}>
              <Typography variant="subtitle2" color="text.secondary">
                Evenness
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Coming soon (placeholder)
              </Typography>
            </Paper>
          </Stack>

          <Box>
            <Typography variant="subtitle1" gutterBottom>
              {ANALYSIS_MODES.find((m) => m.value === analysisMode)?.label || 'Analysis'} Details
            </Typography>
            {renderAnalysisDetail()}
          </Box>
        </Stack>
      </Paper>

      {/* Audio Player Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Audio Player
        </Typography>
        {audioUrl ? (
          <AudioPlayer
            src={audioUrl}
            onTimeUpdate={handleTimeUpdate}
            controls={true}
          />
        ) : (
          <Typography variant="body2" color="text.secondary">
            Audio player will be available when audio file is connected.
          </Typography>
        )}
      </Paper>

      {/* Performance Statistics */}
      {performanceData.analysis_results && (
        <Paper elevation={3} sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Performance Statistics
          </Typography>
          <Stack spacing={1}>
            <Typography variant="body2">
              <strong>DTW Cost:</strong> {performanceData.analysis_results.dtw_cost?.toFixed(2) || 'N/A'}
            </Typography>
            <Typography variant="body2">
              <strong>Matched Notes:</strong> {performanceData.analysis_results.matched_count || 0}
            </Typography>
            <Typography variant="body2">
              <strong>Missed Notes:</strong> {performanceData.analysis_results.missed_count || 0}
            </Typography>
            <Typography variant="body2">
              <strong>Additional Notes:</strong> {performanceData.analysis_results.additional_count || 0}
            </Typography>
            <Typography variant="body2">
              <strong>Time Range:</strong> {performanceData.start_time?.toFixed(2) || 0}s - {performanceData.end_time?.toFixed(2) || 0}s
            </Typography>
          </Stack>
        </Paper>
      )}
    </Box>
  )
}

export default PerformanceDetailPage

