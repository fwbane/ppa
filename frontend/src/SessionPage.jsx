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
  Fab,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import AddIcon from '@mui/icons-material/Add'
import DeleteIcon from '@mui/icons-material/Delete'
import VisibilityIcon from '@mui/icons-material/Visibility'
import LabelIcon from '@mui/icons-material/Label'
import AudioPlayer from './AudioPlayer.jsx'
import SessionPianoRoll from './SessionPianoRoll.jsx'
import GlobalMinimap from './GlobalMinimap.jsx'
import { getSpanColor } from './spanColors.js'

// Custom input component that only updates parent state on blur/enter
// This prevents re-sorting and re-rendering on every keystroke
const EditableTimeCell = ({ value, onChange, rowId, field }) => {
  const [localValue, setLocalValue] = React.useState(value)
  const inputRef = React.useRef(null)

  // Sync local value when parent value changes (e.g., after save/reload)
  React.useEffect(() => {
    setLocalValue(value)
  }, [value])

  const commitChange = () => {
    const numValue = parseFloat(localValue)
    if (!isNaN(numValue) && numValue !== value) {
      onChange(rowId, field, numValue)
    }
  }

  return (
    <Input
      ref={inputRef}
      type="number"
      value={localValue}
      onChange={(e) => setLocalValue(e.target.value)}
      onBlur={commitChange}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault()
          commitChange()
          inputRef.current?.blur()
        }
      }}
      inputProps={{
        step: 0.1,
        min: 0,
        style: { textAlign: 'right', width: '100%' },
      }}
      sx={{ width: '100%' }}
    />
  )
}

const SessionPage = () => {
  const { sessionId } = useParams()
  const navigate = useNavigate()
  const numericSessionId = Number(sessionId)

  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl, setAudioUrl] = React.useState(null)
  const [sessionData, setSessionData] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [isSaving, setIsSaving] = React.useState(false)
  const [saveError, setSaveError] = React.useState(null)
  const [saveSuccess, setSaveSuccess] = React.useState(false)

  // Segments data - will be populated from session spans
  const [segments, setSegments] = React.useState([])

  // Time window for synchronized minimap + plot
  const [timeWindow, setTimeWindow] = React.useState({ start: 0, end: 30 })
  const [sessionNotes, setSessionNotes] = React.useState([])
  const [notesLoading, setNotesLoading] = React.useState(false)

  // Selection state for "Label Selection" flow
  const [pendingSelection, setPendingSelection] = React.useState(null)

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
      if (!sessionId || Number.isNaN(numericSessionId)) {
        navigate('/')
        return
      }

      try {
        const response = await fetch(`/api/v1/sessions/${numericSessionId}`)

        if (!response.ok) {
          throw new Error(`Failed to fetch session: ${response.statusText}`)
        }

        const data = await response.json()
        setSessionData(data)

        // Transform spans into segments for the table
        if (data.spans && Array.isArray(data.spans)) {
          const transformedSegments = data.spans.map((span, index) => {
            const results = span.analysis_results || {}
            const resolvedRefTitle = span.ref_title?.trim() || `Reference ${span.ref_id}`
            return {
              id: `existing-${index}`,
              title: resolvedRefTitle,
              ref_title: resolvedRefTitle,
              startTime: parseFloat((span.start_time || 0.0).toFixed(2)),
              endTime: parseFloat((span.end_time || 0.0).toFixed(2)),
              ref_id: span.ref_id,
              start_note_index: span.start_note_index,
              end_note_index: span.end_note_index,
              span_id: span.span_id, // Store span_id for updates
              span_index: index, // Store index for navigation
              // Add stats for table columns
              numNotes: results.num_notes || 0,
              accuracy: results.percent_right_notes || 0,
              notesPerSecond: results.notes_per_second || 0,
              normalizedDtwCost: results.normalized_dtw_cost || 0,
              meanTimingError: results.average_onset_error || 0,
              togethernessScore: results.togetherness_score || 0,
            }
          })
          setSegments(transformedSegments)
          setNewSegmentIds(new Set())
          setDeletedSegmentIds(new Set())

          // Initialize time window from first span (once)
          if (transformedSegments.length > 0) {
            const firstSpan = transformedSegments[0]
            const spanDuration = firstSpan.endTime - firstSpan.startTime
            const windowSize = Math.max(spanDuration * 1.5, 30)
            setTimeWindow({
              start: Math.max(0, firstSpan.startTime - windowSize * 0.1),
              end: Math.min(data.duration || 100, firstSpan.startTime + windowSize),
            })
          } else if (data.duration) {
            setTimeWindow({ start: 0, end: Math.min(data.duration, 30) })
          }
        } else {
          // No spans found, set empty array
          setSegments([])
          if (data.duration) {
            setTimeWindow({ start: 0, end: Math.min(data.duration, 30) })
          }
        }
      } catch (error) {
        console.error('Error fetching session:', error)
        setSegments([])
      } finally {
        setIsLoading(false)
      }
    }

    fetchSession()
  }, [sessionId, navigate, numericSessionId])

  // Fetch windowed session notes whenever timeWindow changes
  React.useEffect(() => {
    if (!numericSessionId || !sessionData) return

    const fetchNotes = async () => {
      setNotesLoading(true)
      try {
        const params = new URLSearchParams({
          start_time: timeWindow.start.toString(),
          end_time: timeWindow.end.toString(),
          padding: '0.5',
        })
        const response = await fetch(`/api/v1/sessions/${numericSessionId}/notes?${params}`)
        if (!response.ok) {
          throw new Error(`Failed to fetch notes: ${response.statusText}`)
        }
        const notes = await response.json()
        setSessionNotes(notes)
      } catch (error) {
        console.error('Error fetching session notes:', error)
        setSessionNotes([])
      } finally {
        setNotesLoading(false)
      }
    }

    // Debounce note fetching slightly
    const timer = setTimeout(fetchNotes, 100)
    return () => clearTimeout(timer)
  }, [numericSessionId, sessionData, timeWindow])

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
        console.log(
          'Updated segments:',
          updated.map((s) => ({ id: s.id, startTime: s.startTime, endTime: s.endTime })),
        )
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

    const resolvedRefTitle = selectedRef?.title?.trim() || `Reference ${newSpan.ref_id}`
    const newSegment = {
      id: newId,
      title: resolvedRefTitle,
      ref_title: resolvedRefTitle,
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
  const handleDeleteSpan = React.useCallback((segmentId) => {
    setSegments((prev) => {
      const segment = prev.find((s) => s.id === segmentId)
      console.log('=== DELETING SPAN ===')
      console.log('Segment ID:', segmentId)
      console.log('Segment span_id (UUID):', segment?.span_id)

      return prev.filter((seg) => seg.id !== segmentId)
    })

    if (segmentId.startsWith('new-')) {
      setNewSegmentIds((prev) => {
        const newSet = new Set(prev)
        newSet.delete(segmentId)
        return newSet
      })
    } else {
      setDeletedSegmentIds((prev) => new Set([...prev, segmentId]))
    }
  }, [])

  // Handle row click to snap to span
  const handleRowClick = React.useCallback((params) => {
    const seg = params.row
    if (seg.startTime != null && seg.endTime != null) {
      const spanDuration = seg.endTime - seg.startTime
      const windowSize = Math.max(spanDuration * 1.5, 30)
      setTimeWindow({
        start: Math.max(0, seg.startTime - windowSize * 0.1),
        end: Math.min(sessionData?.duration || 100, seg.startTime + windowSize),
      })
    }
  }, [sessionData])

  // Handle range selection from piano roll
  const handleRangeSelected = React.useCallback((selection) => {
    setPendingSelection(selection)
  }, [])

  // Handle "Label Selection" click
  const handleLabelSelection = React.useCallback(() => {
    if (!pendingSelection) return
    setNewSpan({
      ref_id: '',
      startTime: pendingSelection.start.toFixed(2),
      endTime: pendingSelection.end.toFixed(2),
    })
    setAddSpanDialogOpen(true)
    setPendingSelection(null)
  }, [pendingSelection])

  // Memoize segments for DataGrid to prevent re-renders
  const memoizedSegments = React.useMemo(() => segments, [segments])

  // DataGrid columns with editable time fields
  const segmentColumns = React.useMemo(
    () => [
      {
        field: 'title',
        headerName: 'Segment Title',
        flex: 2,
        sortable: true,
        editable: false,
        renderCell: (params) => (
          <Stack direction="row" spacing={1} alignItems="center">
            <Box
              sx={{
                width: 12,
                height: 12,
                borderRadius: '2px',
                bgcolor: getSpanColor(params.row.ref_id),
              }}
            />
            <Typography variant="body2">{params.value}</Typography>
          </Stack>
        ),
      },
      {
        field: 'startTime',
        headerName: 'Start Time (s)',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        renderCell: (params) => (
          <EditableTimeCell
            value={params.value}
            onChange={handleSegmentTimeUpdate}
            rowId={params.row.id}
            field="startTime"
          />
        ),
      },
      {
        field: 'endTime',
        headerName: 'End Time (s)',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        renderCell: (params) => (
          <EditableTimeCell
            value={params.value}
            onChange={handleSegmentTimeUpdate}
            rowId={params.row.id}
            field="endTime"
          />
        ),
      },
      {
        field: 'numNotes',
        headerName: 'Notes',
        flex: 0.8,
        type: 'number',
        sortable: true,
      },
      {
        field: 'accuracy',
        headerName: 'Accuracy (%)',
        flex: 1,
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
        flex: 0.8,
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
        flex: 1,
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
        headerName: 'Timing Err (s)',
        flex: 1,
        type: 'number',
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return ''
          return value.toFixed(3)
        },
      },
      {
        field: 'togethernessScore',
        headerName: 'Togetherness',
        flex: 1,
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
        flex: 1,
        sortable: false,
        editable: false,
        renderCell: (params) => (
          <Stack direction="row" spacing={1}>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                const numericId = numericSessionId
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
    [handleSegmentTimeUpdate, handleDeleteSpan, numericSessionId, navigate],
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
      console.log(
        'Current segments state:',
        segments.map((s) => ({
          id: s.id,
          startTime: s.startTime,
          endTime: s.endTime,
          span_id: s.span_id,
        })),
      )

      const numericId = numericSessionId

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
        // Build a map of user's edited times by span_id for existing segments
        const editedTimesMap = new Map()
        for (const seg of existingSpans) {
          if (seg.span_id) {
            editedTimesMap.set(seg.span_id, {
              startTime: seg.startTime,
              endTime: seg.endTime,
              refTitle: seg.ref_title || seg.title || '',
            })
          }
        }

        // Build spansToUpdate from SERVER data
        // We need to keep:
        // 1. Spans that were already there AND were not deleted by the user
        // 2. Spans that were just added

        const originalSpanIds = new Set(sessionData.spans.map((s) => s.span_id))
        const currentExistingSpanIds = new Set(segments.filter((s) => s.span_id).map((s) => s.span_id))

        const spansToUpdate = updatedSessionData.spans
          .filter((serverSpan) => {
            const isOriginal = originalSpanIds.has(serverSpan.span_id)
            if (!isOriginal) {
              // This is a newly added span (from the spans/add calls above)
              // We definitely want to keep it!
              return true
            }
            // This was an original span, keep it only if it wasn't deleted from our local state
            return currentExistingSpanIds.has(serverSpan.span_id)
          })
          .map((serverSpan) => {
            // Check if user edited this span's times
            const editedTimes = editedTimesMap.get(serverSpan.span_id)

            return {
              span_id: serverSpan.span_id,
              ref_id: serverSpan.ref_id,
              ref_title: editedTimes?.refTitle || serverSpan.ref_title || '',
              start_note_index: serverSpan.start_note_index,
              // Use user's edited times if available, otherwise use server times
              start_time: editedTimes ? editedTimes.startTime : serverSpan.start_time,
              end_time: editedTimes ? editedTimes.endTime : serverSpan.end_time,
            }
          })

        // DEBUG: Log what we're about to send
        console.log('=== SPANS TO UPDATE (sending to backend) ===')
        console.log(`Original count: ${sessionData.spans.length}`)
        console.log(`Current segments count: ${segments.length}`)
        console.log(`Filtered spans to update count: ${spansToUpdate.length}`)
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
      console.log('=== SAVE COMPLETED - Reloading to show updated data ===')
      // Reload session data immediately to show updated DTW alignment
      setTimeout(() => {
        window.location.reload()
      }, 1500) // Short delay to show success message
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
  const duration = sessionData?.duration || 100

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header with back button */}
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Typography variant="h5">Session: {filename}</Typography>
      </Stack>

      {/* Audio Player Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Audio Player
        </Typography>
        {audioUrl ? (
          <AudioPlayer src={audioUrl} onTimeUpdate={handleTimeUpdate} controls={true} />
        ) : (
          <Typography variant="body2" color="text.secondary">
            Audio player will be available when audio file is connected.
          </Typography>
        )}
      </Paper>

      {/* Global Minimap + Session Piano Roll Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Session Piano Roll
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Pan/zoom normally, or hold Shift and drag to select a time range for labeling.
        </Typography>

        {/* Minimap */}
        <Box sx={{ mb: 2 }}>
          <GlobalMinimap
            durationSec={duration}
            spans={segments}
            timeWindow={timeWindow}
            onTimeWindowChange={(start, end) => setTimeWindow({ start, end })}
          />
        </Box>

        {/* Session Piano Roll */}
        <Box sx={{ height: 480, position: 'relative' }}>
          {notesLoading && (
            <Box
              sx={{
                position: 'absolute',
                top: 8,
                right: 8,
                zIndex: 10,
              }}
            >
              <CircularProgress size={24} />
            </Box>
          )}
          <SessionPianoRoll
            sessionNotes={sessionNotes}
            xRange={[timeWindow.start, timeWindow.end]}
            onXRangeChange={(range) => setTimeWindow({ start: range[0], end: range[1] })}
            onRangeSelected={handleRangeSelected}
          />
        </Box>

        {/* Label Selection FAB */}
        {pendingSelection && (
          <Fab
            color="primary"
            variant="extended"
            onClick={handleLabelSelection}
            sx={{ position: 'fixed', bottom: 24, right: 24 }}
          >
            <LabelIcon sx={{ mr: 1 }} />
            Label Selection
          </Fab>
        )}
      </Paper>

      {/* Segments Table Section */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
          <Box>
            <Typography variant="h6" gutterBottom>
              Detected Segments
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Click a row to snap the view. Edit times and save to re-align.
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
              rows={memoizedSegments}
              columns={segmentColumns}
              disableRowSelectionOnClick={false}
              onRowClick={handleRowClick}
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
          <Button
            onClick={() => {
              setAddSpanDialogOpen(false)
              setNewSpan({ ref_id: '', startTime: '', endTime: '' })
            }}
          >
            Cancel
          </Button>
          <Button
            onClick={handleAddSpan}
            variant="contained"
            disabled={
              !newSpan.ref_id ||
              !newSpan.startTime ||
              !newSpan.endTime ||
              parseFloat(newSpan.startTime) >= parseFloat(newSpan.endTime)
            }
          >
            Add Segment
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

export default SessionPage
