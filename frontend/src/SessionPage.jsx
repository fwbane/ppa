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
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  MenuItem,
  IconButton,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import AddIcon from '@mui/icons-material/Add'
import DeleteIcon from '@mui/icons-material/Delete'
import VisibilityIcon from '@mui/icons-material/Visibility'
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
  
  // Add span dialog state
  const [addSpanDialogOpen, setAddSpanDialogOpen] = React.useState(false)
  const [newSpan, setNewSpan] = React.useState({
    ref_id: '',
    startTime: '',
    endTime: '',
  })
  const [references, setReferences] = React.useState([])
  const [isLoadingReferences, setIsLoadingReferences] = React.useState(false)
  
  // Track which segments are new (need alignment) and which are deleted
  const [newSegmentIds, setNewSegmentIds] = React.useState(new Set())
  const [deletedSegmentIds, setDeletedSegmentIds] = React.useState(new Set())

  // Fetch references for add span dialog
  React.useEffect(() => {
    const fetchReferences = async () => {
      setIsLoadingReferences(true)
      try {
        const response = await fetch('/api/v1/references')
        if (!response.ok) {
          throw new Error(`Failed to fetch references: ${response.statusText}`)
        }
        const data = await response.json()
        setReferences(data)
      } catch (error) {
        console.error('Error fetching references:', error)
      } finally {
        setIsLoadingReferences(false)
      }
    }
    fetchReferences()
  }, [])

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
            id: `existing-${index}`,
            title: span.ref_title || `Reference ${span.ref_id}`,
            startTime: span.start_time || 0.0,
            endTime: span.end_time || 0.0,
            ref_id: span.ref_id,
            start_note_index: span.start_note_index,
            end_note_index: span.end_note_index,
            span_id: span.span_id, // Store span_id for updates
            span_index: index, // Store index for navigation
          }))
          setSegments(transformedSegments)
          setNewSegmentIds(new Set())
          setDeletedSegmentIds(new Set())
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
      console.log(`handleSegmentTimeUpdate called: id=${id}, field=${field}, value=${value}`)
      setSegments((prev) => {
        const updated = prev.map((seg) => {
          if (seg.id === id) {
            const numValue = parseFloat(value)
            if (!isNaN(numValue)) {
              console.log(`Updating segment ${id}: ${field} = ${numValue}`)
              return { ...seg, [field]: numValue }
            }
          }
          return seg
        })
        console.log('Updated segments:', updated.map(s => ({ id: s.id, startTime: s.startTime, endTime: s.endTime })))
        return updated
      })
    },
    [],
  )

  // Handle adding new span
  const handleAddSpan = () => {
    if (!newSpan.ref_id || !newSpan.startTime || !newSpan.endTime) {
      return
    }

    const selectedRef = references.find((r) => r.id === parseInt(newSpan.ref_id))
    const newId = `new-${Date.now()}`
    
    const newSegment = {
      id: newId,
      title: selectedRef?.title || `Reference ${newSpan.ref_id}`,
      startTime: parseFloat(newSpan.startTime),
      endTime: parseFloat(newSpan.endTime),
      ref_id: parseInt(newSpan.ref_id),
      start_note_index: null, // Will be calculated on backend
      end_note_index: null, // Will be calculated on backend
      span_index: segments.length, // Will be updated after save
    }

    setSegments((prev) => [...prev, newSegment])
    setNewSegmentIds((prev) => new Set([...prev, newId]))
    setAddSpanDialogOpen(false)
    setNewSpan({ ref_id: '', startTime: '', endTime: '' })
  }

  // Handle deleting span
  const handleDeleteSpan = (segmentId) => {
    if (segmentId.startsWith('new-')) {
      // Remove from segments and newSegmentIds
      setSegments((prev) => prev.filter((seg) => seg.id !== segmentId))
      setNewSegmentIds((prev) => {
        const newSet = new Set(prev)
        newSet.delete(segmentId)
        return newSet
      })
    } else {
      // Mark as deleted
      setSegments((prev) => prev.filter((seg) => seg.id !== segmentId))
      setDeletedSegmentIds((prev) => new Set([...prev, segmentId]))
    }
  }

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
      {
        field: 'actions',
        headerName: 'Actions',
        flex: 1,
        sortable: false,
        editable: false,
        renderCell: (params) => (
          <Stack direction="row" spacing={1}>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                const numericId = sessionId.replace('sess-', '')
                // Use span_index if available, otherwise try to find it from the segment
                let performanceId = params.row.span_index
                if (performanceId === undefined) {
                  // Try to extract from id (existing-{index})
                  const idMatch = params.row.id.match(/existing-(\d+)/)
                  performanceId = idMatch ? parseInt(idMatch[1]) : 0
                }
                navigate(`/sessions/${numericId}/performances/${performanceId}`)
              }}
              color="primary"
              aria-label="View performance details"
            >
              <VisibilityIcon fontSize="small" />
            </IconButton>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                handleDeleteSpan(params.row.id)
              }}
              color="error"
              aria-label="Delete segment"
            >
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Stack>
        ),
      },
    ],
    [handleSegmentTimeUpdate],
  )

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  const handleSave = async () => {
    if (!sessionId) {
      return
    }

    setIsSaving(true)
    setSaveError(null)
    setSaveSuccess(false)

    try {
      // DEBUG: Log current segments state at start of save
      console.log('=== HANDLE SAVE START ===')
      console.log('Current segments state:', segments.map(s => ({
        id: s.id,
        startTime: s.startTime,
        endTime: s.endTime,
        span_id: s.span_id
      })))
      
      // Extract numeric ID if it's in 'sess-{id}' format
      const numericId = sessionId.replace('sess-', '')
      
      // Separate existing spans (to update) and new spans (to create with alignment)
      const existingSpans = segments.filter((seg) => !seg.id.startsWith('new-'))
      const newSpans = segments.filter((seg) => seg.id.startsWith('new-'))

      // First, create alignments for new spans
      if (newSpans.length > 0) {
        for (const newSpan of newSpans) {
          const addResponse = await fetch(`/api/v1/sessions/${numericId}/spans/add`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
            },
            body: JSON.stringify({
              ref_id: newSpan.ref_id,
              start_time: newSpan.startTime,
              end_time: newSpan.endTime,
            }),
          })

          if (!addResponse.ok) {
            const errorData = await addResponse.json().catch(() => ({ detail: addResponse.statusText }))
            throw new Error(errorData.detail || `Failed to add span: ${addResponse.statusText}`)
          }
        }
      }

      // Reload session data to get the newly created spans with proper IDs
      const sessionResponse = await fetch(`/api/v1/sessions/${numericId}`)
      if (!sessionResponse.ok) {
        throw new Error(`Failed to reload session: ${sessionResponse.statusText}`)
      }
      const updatedSessionData = await sessionResponse.json()

      // Update segments with the new data from server (to get proper IDs and indices)
      if (updatedSessionData.spans && Array.isArray(updatedSessionData.spans)) {
        // Map our current segments to the updated spans by matching ref_id and time
        const updatedSegments = segments.map((seg) => {
          // For new spans, find the matching span in the updated session data
          if (seg.id.startsWith('new-')) {
            const matchingSpan = updatedSessionData.spans.find(
              (span) =>
                span.ref_id === seg.ref_id &&
                Math.abs(span.start_time - seg.startTime) < 0.1 &&
                Math.abs(span.end_time - seg.endTime) < 0.1
            )
            if (matchingSpan) {
              return {
                id: `existing-${updatedSessionData.spans.indexOf(matchingSpan)}`,
                title: matchingSpan.ref_title || `Reference ${matchingSpan.ref_id}`,
                start_time: seg.startTime, // Use user's edited time
                end_time: seg.endTime, // Use user's edited time
                ref_id: matchingSpan.ref_id,
                start_note_index: matchingSpan.start_note_index,
                end_note_index: matchingSpan.end_note_index,
                span_id: matchingSpan.span_id, // Preserve span_id
              }
            }
          }
          // For existing spans, find the matching span and update times
          const matchingSpan = updatedSessionData.spans.find(
            (span) =>
              span.ref_id === seg.ref_id &&
              span.start_note_index === seg.start_note_index
          )
          if (matchingSpan) {
            return {
              ...seg,
              start_time: seg.startTime, // Use user's edited time
              end_time: seg.endTime, // Use user's edited time
              span_id: matchingSpan.span_id || seg.span_id, // Preserve span_id
            }
          }
          return seg
        }).filter((seg) => seg !== null)

        // Now update all spans with the edited times
        const spansToUpdate = updatedSegments.map((seg) => ({
          span_id: seg.span_id, // Include span_id for reliable matching
          ref_id: seg.ref_id,
          start_note_index: seg.start_note_index,
          start_time: seg.startTime,
          end_time: seg.endTime,
        }))

        // DEBUG: Log what we're about to send
        console.log('=== SPANS TO UPDATE (sending to backend) ===')
        console.log(spansToUpdate)

        const updateResponse = await fetch(`/api/v1/sessions/${numericId}/spans`, {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(spansToUpdate),
        })

        if (!updateResponse.ok) {
          const errorData = await updateResponse.json().catch(() => ({ detail: updateResponse.statusText }))
          throw new Error(errorData.detail || `Failed to save: ${updateResponse.statusText}`)
        }
      }

      setSaveSuccess(true)
      // DEBUG: Don't reload immediately so we can see console logs
      console.log('=== SAVE COMPLETED - Check logs above ===')
      // Clear success message after 10 seconds and reload session data
      setTimeout(() => {
        setSaveSuccess(false)
        // Reload session to get updated data with proper IDs
        window.location.reload()
      }, 10000) // Extended to 10 seconds for debugging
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
          <Stack direction="row" spacing={2}>
            <Button
              variant="outlined"
              color="primary"
              onClick={() => setAddSpanDialogOpen(true)}
              startIcon={<AddIcon />}
            >
              Add Segment
            </Button>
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

      {/* Add Span Dialog */}
      <Dialog open={addSpanDialogOpen} onClose={() => setAddSpanDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Add New Segment</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              select
              label="Reference Piece"
              value={newSpan.ref_id}
              onChange={(e) => setNewSpan((prev) => ({ ...prev, ref_id: e.target.value }))}
              fullWidth
              required
              disabled={isLoadingReferences}
            >
              {references.map((ref) => (
                <MenuItem key={ref.id} value={ref.id}>
                  {ref.title || `Reference ${ref.id}`} {ref.composer ? `- ${ref.composer}` : ''}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label="Start Time (seconds)"
              type="number"
              value={newSpan.startTime}
              onChange={(e) => setNewSpan((prev) => ({ ...prev, startTime: e.target.value }))}
              fullWidth
              required
              inputProps={{ step: 0.1, min: 0 }}
              helperText="Start time of the segment in the performance"
            />
            <TextField
              label="End Time (seconds)"
              type="number"
              value={newSpan.endTime}
              onChange={(e) => setNewSpan((prev) => ({ ...prev, endTime: e.target.value }))}
              fullWidth
              required
              inputProps={{ step: 0.1, min: 0 }}
              helperText="End time of the segment in the performance"
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => {
            setAddSpanDialogOpen(false)
            setNewSpan({ ref_id: '', startTime: '', endTime: '' })
          }}>
            Cancel
          </Button>
          <Button
            onClick={handleAddSpan}
            variant="contained"
            disabled={!newSpan.ref_id || !newSpan.startTime || !newSpan.endTime || parseFloat(newSpan.startTime) >= parseFloat(newSpan.endTime)}
          >
            Add Segment
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

export default SessionPage

