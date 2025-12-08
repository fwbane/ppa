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
import PianoRollChart from './PianoRollChart.jsx'

const ANALYSIS_MODES = [
  { value: 'timing', label: 'Timing' },
  { value: 'duration', label: 'Duration' },
  { value: 'dynamics', label: 'Dynamics' },
  { value: 'evenness', label: 'Evenness' },
  { value: 'overall', label: 'Overall' },
]

const PerformanceDetailPage = () => {
  const { sessionId, performanceId } = useParams()
  const navigate = useNavigate()

  const [sessionData, setSessionData] = React.useState(null)
  const [performanceData, setPerformanceData] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [error, setError] = React.useState(null)
  const [analysisMode, setAnalysisMode] = React.useState('overall')
  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)

  // Fetch session and performance data
  React.useEffect(() => {
    const fetchPerformance = async () => {
      if (!sessionId || performanceId === undefined) {
        navigate('/')
        return
      }

      setIsLoading(true)
      setError(null)

      try {
        const numericId = sessionId.replace('sess-', '')
        const response = await fetch(`/api/v1/sessions/${numericId}`)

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

  // Transform performance notes for PianoRollChart
  const pianoRollNotes = React.useMemo(() => {
    if (!performanceData?.analysis_results?.notes) {
      return []
    }

    return performanceData.analysis_results.notes.map((note) => ({
      time_start: note.start_time,
      time_end: note.end_time,
      pitch: note.pitch,
      status: note.match_type === 'matched' ? 'correct' : note.match_type === 'missed' ? 'missed' : 'extra',
      error_category: note.error_category || null,
      velocity: note.velocity,
      signed_timing_error: note.signed_timing_error,
      error_cost: note.error_cost,
    }))
  }, [performanceData])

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

      {/* Analysis Mode Selector */}
      <Paper elevation={3} sx={{ p: 2 }}>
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

      {/* Performance Piano Roll */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Performance Piano Roll - {ANALYSIS_MODES.find((m) => m.value === analysisMode)?.label || 'Overall'}
        </Typography>
        {pianoRollNotes.length > 0 ? (
          <PianoRollChart notes={pianoRollNotes} currentTime={currentTime} />
        ) : (
          <Typography variant="body2" color="text.secondary">
            No performance notes available.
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

