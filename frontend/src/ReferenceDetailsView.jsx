import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Box, Paper, Typography, Button, Stack, CircularProgress, Alert } from '@mui/material'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import PianoRollChart from './PianoRollChart.jsx'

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
  const [referenceNotes, setReferenceNotes] = React.useState([])
  const [error, setError] = React.useState(null)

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

        // Extract notes for piano roll
        if (refData.notes && Array.isArray(refData.notes)) {
          setReferenceNotes(refData.notes)
        } else {
          setReferenceNotes([])
        }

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

