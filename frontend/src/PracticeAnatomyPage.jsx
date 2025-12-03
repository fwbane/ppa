import * as React from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Input,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import AudioPlayer from './AudioPlayer.jsx'
import PianoRollChart from './PianoRollChart.jsx'

const PracticeAnatomyPage = () => {
  const location = useLocation()
  const navigate = useNavigate()
  const file = location.state?.file

  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)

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

  // Dummy segmentation data - now with start/end times in seconds
  const [segments, setSegments] = React.useState([
    {
      id: 1,
      title: 'Bach Cello Suite No.1 - Prelude',
      startTime: 0.0,
      endTime: 45.5,
    },
    {
      id: 2,
      title: 'Mozart Violin Concerto No.3 - 1st Movement',
      startTime: 50.2,
      endTime: 120.8,
    },
    {
      id: 3,
      title: 'Chopin Etude Op.10 No.3',
      startTime: 125.0,
      endTime: 180.3,
    },
  ])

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

  // Create blob URL from file
  React.useEffect(() => {
    if (file) {
      const url = URL.createObjectURL(file)
      setAudioUrl(url)

      // Cleanup: revoke object URL when component unmounts
      return () => {
        URL.revokeObjectURL(url)
      }
    } else {
      // If no file, redirect back to home
      navigate('/')
    }
  }, [file, navigate])

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  if (!file) {
    return null // Will redirect in useEffect
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header with back button */}
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Typography variant="h5">
          Practice Anatomy: {file.name}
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
            Loading audio...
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
        <Typography variant="h6" gutterBottom>
          Segments
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Edit the start and end times for each detected segment:
        </Typography>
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
          />
        </Box>
      </Paper>
    </Box>
  )
}

export default PracticeAnatomyPage

