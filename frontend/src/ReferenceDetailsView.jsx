import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Box, Paper, Typography, Button, Stack, CircularProgress, Alert } from '@mui/material'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import PianoRollChart from './PianoRollChart.jsx'

/**
 * ReferenceDetailsView component
 *
 * Displays historical practice data and the reference piece piano roll.
 * Fetches mock data for a single reference piece.
 *
 * Route: /reference/:referenceId
 */
const ReferenceDetailsView = () => {
  const { referenceId } = useParams()
  const navigate = useNavigate()

  const [isLoading, setIsLoading] = React.useState(true)
  const [referenceData, setReferenceData] = React.useState(null)
  const [historicalData, setHistoricalData] = React.useState([])
  const [referenceNotes, setReferenceNotes] = React.useState([])

  // Mock data fetch - simulate API call
  React.useEffect(() => {
    // Simulate loading
    const timer = setTimeout(() => {
      // Mock reference piece data
      const mockReference = {
        id: referenceId || 1,
        title: 'Bach Cello Suite No.1 - Prelude',
        composer: 'Johann Sebastian Bach',
        performer: 'Reference Performance',
        note_count: 150,
      }

      // Mock historical practice data (last 10 practice sessions)
      const mockHistorical = [
        { date: '2024-10-15', alignment_score: 72.5 },
        { date: '2024-10-22', alignment_score: 75.2 },
        { date: '2024-10-29', alignment_score: 78.1 },
        { date: '2024-11-05', alignment_score: 76.8 },
        { date: '2024-11-12', alignment_score: 81.3 },
        { date: '2024-11-19', alignment_score: 83.7 },
        { date: '2024-11-26', alignment_score: 85.2 },
        { date: '2024-12-03', alignment_score: 87.9 },
        { date: '2024-12-10', alignment_score: 89.4 },
        { date: '2024-12-17', alignment_score: 91.2 },
      ]

      // Mock reference notes (un-annotated, all correct)
      // Creating a simple melody pattern for demonstration
      const mockReferenceNotes = []
      const pitches = [60, 62, 64, 65, 67, 69, 71, 72] // C major scale
      let currentTime = 0.5

      for (let i = 0; i < 50; i++) {
        const pitchIndex = i % pitches.length
        const pitch = pitches[pitchIndex]

        // Add some variation to create a melody
        if (i % 8 === 0) {
          // Every 8th note, add an octave jump
          mockReferenceNotes.push({
            time_start: currentTime,
            pitch: pitch + 12, // Octave higher
            status: 'correct',
            error_category: null,
          })
        } else {
          mockReferenceNotes.push({
            time_start: currentTime,
            pitch: pitch,
            status: 'correct',
            error_category: null,
          })
        }

        // Increment time (quarter notes at 120 BPM = 0.5s each)
        currentTime += 0.5

        // Add some rhythm variation
        if (i % 4 === 0) {
          currentTime += 0.25 // Slight pause
        }
      }

      setReferenceData(mockReference)
      setReferenceNotes(mockReferenceNotes)
      setHistoricalData(mockHistorical)
      setIsLoading(false)
    }, 500) // Simulate 500ms loading time

    return () => clearTimeout(timer)
  }, [referenceId])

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

  if (!referenceData) {
    return (
      <Alert severity="error">
        Reference piece not found.
      </Alert>
    )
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

      {/* Reference Piano Roll Chart Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Reference Piece Piano Roll
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Un-annotated reference score visualization
        </Typography>
        {referenceNotes.length > 0 ? (
          <PianoRollChart notes={referenceNotes} currentTime={0} />
        ) : (
          <Typography variant="body2" color="text.secondary">
            No reference notes available.
          </Typography>
        )}
      </Paper>
    </Box>
  )
}

export default ReferenceDetailsView

