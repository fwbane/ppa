import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Input,
  Alert,
  CircularProgress,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import AudioPlayer from './AudioPlayer.jsx'
import PianoRollChart from './PianoRollChart.jsx'

const SessionPage = () => {
  const { sessionId } = useParams()
  const navigate = useNavigate()

  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)
  const [sessionData, setSessionData] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [isSaving, setIsSaving] = React.useState(false)
  const [saveError, setSaveError] = React.useState(null)
  const [saveSuccess, setSaveSuccess] = React.useState(false)

  // Dummy notes data for PianoRollChart
  const dummyNotes = React.useMemo(
    () => [
      { time_start: 0.5, pitch: 60, status: 'correct', error_category: 'late_1' },
      { time_start: 1.0, pitch: 62, status: 'correct', error_category: null },
      { time_start: 1.5, pitch: 64, status: 'correct', error_category: 'early_1' },
      { time_start: 2.0, pitch: 65, status: 'extra' },
      { time_start: 2.5, pitch: 67, status: 'correct', error_category: 'very_late' },
      { time_start: 3.0, pitch: 69, status: 'missed' },
      { time_start: 3.5, pitch: 60, status: 'correct', error_category: 'very_early' },
      { time_start: 4.0, pitch: 62, status: 'correct', error_category: 'late_3' },
      { time_start: 4.5, pitch: 64, status: 'correct', error_category: 'early_3' },
      { time_start: 5.0, pitch: 65, status: 'correct', error_category: null },
    ],
    [],
  )

  // Segments data - will be populated from session spans
  const [segments, setSegments] = React.useState([])

  // Fetch session data
  React.useEffect(() => {
    const fetchSession = async () => {
      if (!sessionId) {
        navigate('/')
        return
      }

      try {
        // Extract numeric ID if it's in 'sess-{id}' format
        const numericId = sessionId.replace('sess-', '')
        const response = await fetch(`/api/v1/sessions/${numericId}`)

        if (!response.ok) {
          throw new Error(`Failed to fetch session: ${response.statusText}`)
        }

        const data = await response.json()
        setSessionData(data)

        // Transform spans into segments for the table
        if (data.spans && Array.isArray(data.spans)) {
          const transformedSegments = data.spans.map((span, index) => ({
            id: index + 1,
            title: span.ref_title || `Reference ${span.ref_id}`,
            startTime: span.start_time || 0.0,
            endTime: span.end_time || 0.0,
            ref_id: span.ref_id,
            start_note_index: span.start_note_index,
            end_note_index: span.end_note_index,
          }))
          setSegments(transformedSegments)
        } else {
          // No spans found, set empty array
          setSegments([])
        }
      } catch (error) {
        console.error('Error fetching session:', error)
        setSegments([])
      } finally {
        setIsLoading(false)
      }
    }

    fetchSession()
  }, [sessionId, navigate])

  // Handle segment time updates
  const handleSegmentTimeUpdate = React.useCallback(
    (id, field, value) => {
      setSegments((prev) =>
        prev.map((seg) => {
          if (seg.id === id) {
            const numValue = parseFloat(value)
            if (!isNaN(numValue)) {
              return { ...seg, [field]: numValue }
            }
          }
          return seg
        }),
      )
    },
    [],
  )

  // DataGrid columns with editable time fields
  const segmentColumns = React.useMemo(
    () => [
      {
        field: 'title',
        headerName: 'Segment Title',
        flex: 2,
        sortable: true,
        editable: false,
      },
      {
        field: 'startTime',
        headerName: 'Start Time (s)',
        flex: 1,
        sortable: true,
        editable: true,
        type: 'number',
        renderCell: (params) => (
          <Input
            type="number"
            value={params.value}
            onChange={(e) =>
              handleSegmentTimeUpdate(params.row.id, 'startTime', e.target.value)
            }
            inputProps={{
              step: 0.1,
              min: 0,
              style: { textAlign: 'right', width: '100%' },
            }}
            sx={{ width: '100%' }}
          />
        ),
      },
      {
        field: 'endTime',
        headerName: 'End Time (s)',
        flex: 1,
        sortable: true,
        editable: true,
        type: 'number',
        renderCell: (params) => (
          <Input
            type="number"
            value={params.value}
            onChange={(e) =>
              handleSegmentTimeUpdate(params.row.id, 'endTime', e.target.value)
            }
            inputProps={{
              step: 0.1,
              min: 0,
              style: { textAlign: 'right', width: '100%' },
            }}
            sx={{ width: '100%' }}
          />
        ),
      },
    ],
    [handleSegmentTimeUpdate],
  )

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  const handleSave = async () => {
    if (!sessionId || segments.length === 0) {
      return
    }

    setIsSaving(true)
    setSaveError(null)
    setSaveSuccess(false)

    try {
      // Extract numeric ID if it's in 'sess-{id}' format
      const numericId = sessionId.replace('sess-', '')
      
      // Prepare spans data for API (only send what we need to update)
      const spansToUpdate = segments.map((seg) => ({
        ref_id: seg.ref_id,
        start_note_index: seg.start_note_index,
        start_time: seg.startTime,
        end_time: seg.endTime,
      }))

      const response = await fetch(`/api/v1/sessions/${numericId}/spans`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(spansToUpdate),
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: response.statusText }))
        throw new Error(errorData.detail || `Failed to save: ${response.statusText}`)
      }

      setSaveSuccess(true)
      // Clear success message after 3 seconds
      setTimeout(() => setSaveSuccess(false), 3000)
    } catch (error) {
      console.error('Error saving segments:', error)
      setSaveError(error.message || 'Failed to save segments')
    } finally {
      setIsSaving(false)
    }
  }

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
        <Typography variant="body1" color="text.secondary">
          Loading session...
        </Typography>
      </Box>
    )
  }

  const filename = sessionData?.filename || 'Unknown'

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header with back button */}
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Typography variant="h5">
          Session: {filename}
        </Typography>
      </Stack>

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

      {/* Full Recording Piano Roll Chart Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Full Recording Piano Roll
        </Typography>
        <PianoRollChart notes={dummyNotes} currentTime={currentTime} />
      </Paper>

      {/* Segments Table Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
          <Box>
            <Typography variant="h6" gutterBottom>
              Detected Segments
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Edit the start and end times for each detected segment:
            </Typography>
          </Box>
          {segments.length > 0 && (
            <Button
              variant="contained"
              color="primary"
              onClick={handleSave}
              disabled={isSaving}
              startIcon={isSaving ? <CircularProgress size={20} /> : null}
            >
              {isSaving ? 'Saving...' : 'Save Changes'}
            </Button>
          )}
        </Stack>
        {saveError && (
          <Alert severity="error" sx={{ mb: 2 }} onClose={() => setSaveError(null)}>
            {saveError}
          </Alert>
        )}
        {saveSuccess && (
          <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSaveSuccess(false)}>
            Changes saved successfully!
          </Alert>
        )}
        {segments.length === 0 ? (
          <Box sx={{ p: 3, textAlign: 'center' }}>
            <Typography variant="body2" color="text.secondary">
              No segments detected in this session.
            </Typography>
          </Box>
        ) : (
          <Box sx={{ height: 400, width: '100%' }}>
            <DataGrid
              rows={segments}
              columns={segmentColumns}
              disableRowSelectionOnClick
              sortingOrder={['asc', 'desc']}
              initialState={{
                sorting: {
                  sortModel: [{ field: 'startTime', sort: 'asc' }],
                },
              }}
              defaultSortModel={[{ field: 'startTime', sort: 'asc' }]}
            />
          </Box>
        )}
      </Paper>
    </Box>
  )
}

export default SessionPage

