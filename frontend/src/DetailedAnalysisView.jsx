import * as React from 'react'
import { useParams, useLocation } from 'react-router-dom'
import { Box, Paper, Typography, Grid, CircularProgress, Alert } from '@mui/material'
import AudioPlayer from './AudioPlayer.jsx'
import PianoRollChart from './PianoRollChart.jsx'
import { useAnalysis } from './hooks/useAnalysis'

/**
 * DetailedAnalysisView component
 * 
 * Fetches analysis data and displays:
 * - AudioPlayer and PianoRollChart side-by-side
 * - Synchronized currentTime between player and chart
 * 
 * Expected data format (from API):
 * {
 *   id: number,
 *   filename: string,
 *   duration: number,
 *   spans: Array<{
 *     ref_id: number,
 *     ref_title: string,
 *     start_note_index: number,
 *     end_note_index: number,
 *     analysis_results: {
 *       dtw_cost: number,
 *       avg_tempo_ratio: number,
 *       notes: Array<{
 *         pitch: number,
 *         start_time: number,
 *         end_time: number,
 *         velocity: number,
 *         match_type: 'matched' | 'missed' | 'additional',
 *         error_category: 'very_early' | 'early_3' | 'early_1' | 'neutral' | 'late_1' | 'late_3' | 'very_late',
 *         signed_timing_error: number
 *       }>
 *     }
 *   }>
 * }
 */
const DetailedAnalysisView = () => {
  const { sessionId } = useParams()
  const location = useLocation()
  const file = location.state?.file

  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)

  // Fetch analysis data
  const {
    data: analysisData,
    isLoading,
    isError,
    error,
  } = useAnalysis(sessionId)

  // Transform analysis data to PianoRollChart format
  const notes = React.useMemo(() => {
    if (!analysisData?.spans) {
      return []
    }

    // Flatten all notes from all spans
    const allNotes = []
    analysisData.spans.forEach((span) => {
      if (span.analysis_results?.notes) {
        span.analysis_results.notes.forEach((note) => {
          // Map match_type to status for PianoRollChart
          let status = 'correct'
          if (note.match_type === 'missed') {
            status = 'missed'
          } else if (note.match_type === 'additional') {
            status = 'extra'
          } else if (note.match_type === 'matched') {
            status = 'correct'
          }

          allNotes.push({
            time_start: note.start_time,
            time_end: note.end_time,
            pitch: note.pitch,
            status: status,
            error_category: note.error_category || null,
          })
        })
      }
    })

    // Sort by time_start
    return allNotes.sort((a, b) => a.time_start - b.time_start)
  }, [analysisData])

  // Create blob URL from file if available
  React.useEffect(() => {
    if (file) {
      const url = URL.createObjectURL(file)
      setAudioUrl(url)

      return () => {
        URL.revokeObjectURL(url)
      }
    }
  }, [file])

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  // Loading state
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

  // Error state
  if (isError) {
    return (
      <Alert severity="error">
        Failed to load analysis data: {error?.message || 'Unknown error'}
      </Alert>
    )
  }

  // No data state
  if (!analysisData) {
    return (
      <Alert severity="info">
        No analysis data available for this session.
      </Alert>
    )
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header */}
      <Paper elevation={2} sx={{ p: 2 }}>
        <Typography variant="h5" gutterBottom>
          Detailed Analysis
        </Typography>
        {analysisData.filename && (
          <Typography variant="body2" color="text.secondary">
            File: {analysisData.filename}
          </Typography>
        )}
        {analysisData.duration && (
          <Typography variant="body2" color="text.secondary">
            Duration: {analysisData.duration.toFixed(2)}s
          </Typography>
        )}
      </Paper>

      {/* Audio Player and Piano Roll Chart - Side by Side */}
      <Grid container spacing={3}>
        {/* Left Column: Audio Player */}
        <Grid item xs={12} md={6}>
          <Paper elevation={3} sx={{ p: 3, height: '100%' }}>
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
                No audio file available. Please upload a file to view analysis.
              </Typography>
            )}
          </Paper>
        </Grid>

        {/* Right Column: Piano Roll Chart */}
        <Grid item xs={12} md={6}>
          <Paper elevation={3} sx={{ p: 3, height: '100%' }}>
            <Typography variant="h6" gutterBottom>
              Piano Roll Visualization
            </Typography>
            {notes.length > 0 ? (
              <PianoRollChart notes={notes} currentTime={currentTime} />
            ) : (
              <Typography variant="body2" color="text.secondary">
                No note data available for visualization.
              </Typography>
            )}
          </Paper>
        </Grid>
      </Grid>

      {/* Analysis Summary */}
      {analysisData.spans && analysisData.spans.length > 0 && (
        <Paper elevation={3} sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Analysis Summary
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {analysisData.spans.length} reference piece(s) detected in this
            practice session.
          </Typography>
        </Paper>
      )}
    </Box>
  )
}

export default DetailedAnalysisView

