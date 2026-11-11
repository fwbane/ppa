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
import MidiPlaybackControls from './MidiPlaybackControls.jsx'
import useMidiPlayback from './hooks/useMidiPlayback.js'
import SessionPianoRoll from './SessionPianoRoll.jsx'
import GlobalMinimap from './GlobalMinimap.jsx'
import { getSpanColor } from './spanColors.js'
import { getPractice, getPracticeStatus, listReferences, addSegment, updateSegment, deleteSegment } from './api/client'
import { isProcessing, pollWhileProcessing } from './practiceStatus.js'

// The new backend is milliseconds-native throughout (onset/duration/segment
// times); this page keeps working in seconds internally to match its
// existing labels/UX ("Start Time (s)" etc.) and GlobalMinimap/
// SessionPianoRoll's second-based conventions, converting only at the API
// boundary.
const MS_PER_SECOND = 1000

// Initial piano-roll window: around the first detected segment, else the
// first 30 s of the practice. null when there is nothing to base it on.
const initialTimeWindow = (detail) => {
  if (detail.segments.length > 0) {
    const first = detail.segments[0]
    const startSec = first.start_time / MS_PER_SECOND
    const endSec = first.end_time / MS_PER_SECOND
    const windowSize = Math.max((endSec - startSec) * 1.5, 30)
    return { start: Math.max(0, startSec - windowSize * 0.1), end: startSec + windowSize }
  }
  if (detail.duration_ms) {
    return { start: 0, end: Math.min(detail.duration_ms / MS_PER_SECOND, 30) }
  }
  return null
}

// Custom input component that only updates parent state on blur/enter
// This prevents re-sorting and re-rendering on every keystroke
const EditableTimeCell = ({ value, onChange, rowId, field }) => {
  const [localValue, setLocalValue] = React.useState(value)
  const inputRef = React.useRef(null)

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

// Playback lives in its own memoized component: the hook updates currentTime
// every animation frame, and that must not re-render the whole page (the
// session piano roll would re-run Plotly on each frame).
const SessionPlayback = React.memo(({ notes, startAt }) => {
  const { isPlaying, currentTime, play, pause } = useMidiPlayback(notes)
  return (
    <MidiPlaybackControls
      isPlaying={isPlaying}
      currentTime={currentTime}
      onPlay={() => play(startAt)}
      onPause={pause}
      disabled={notes.length === 0}
      hint="Plays from the left edge of the piano-roll window."
    />
  )
})
SessionPlayback.displayName = 'SessionPlayback'

const SessionPage = () => {
  const { practiceId } = useParams()
  const navigate = useNavigate()

  const [practice, setPractice] = React.useState(null)
  const [references, setReferences] = React.useState([])
  const [isLoading, setIsLoading] = React.useState(true)
  const [loadError, setLoadError] = React.useState(null)
  const [isSaving, setIsSaving] = React.useState(false)
  const [saveError, setSaveError] = React.useState(null)
  const [saveSuccess, setSaveSuccess] = React.useState(false)

  // segment_id -> { startTime, endTime, referenceId } (seconds) for edits
  // not yet sent to the backend. Save only sends the segments present here.
  const [segmentEdits, setSegmentEdits] = React.useState({})

  const [timeWindow, setTimeWindow] = React.useState({ start: 0, end: 30 })
  const [pendingSelection, setPendingSelection] = React.useState(null)
  const [addSpanDialogOpen, setAddSpanDialogOpen] = React.useState(false)
  const [newSpan, setNewSpan] = React.useState({ referenceId: '', startTime: '', endTime: '' })

  const referenceById = React.useMemo(() => new Map(references.map((r) => [r.reference_id, r])), [references])

  const reloadPractice = React.useCallback(async () => {
    const detail = await getPractice(practiceId)
    setPractice(detail)
    return detail
  }, [practiceId])

  React.useEffect(() => {
    let cancelled = false
    setIsLoading(true)
    setLoadError(null)

    Promise.all([reloadPractice(), listReferences({ limit: 200 })])
      .then(([detail, refList]) => {
        if (cancelled) return
        setReferences(refList.items)
        const nextWindow = initialTimeWindow(detail)
        if (nextWindow) setTimeWindow(nextWindow)
      })
      .catch((err) => {
        if (!cancelled) {
          console.error('Error loading session:', err)
          setLoadError(err.message || 'Failed to load session')
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [practiceId, reloadPractice])

  // A fresh upload is analyzed in the background: poll the lightweight status
  // endpoint until it is 'ready' or 'failed', then fetch the full detail once
  // and snap the view to the first detected segment.
  const practiceStatus = practice?.status
  React.useEffect(() => {
    if (practiceStatus !== 'processing') return undefined
    // Guards the detail fetch below: pollWhileProcessing's own cancel only
    // covers the status fetch, so without this a detail that resolves after
    // unmount or a practiceId change would overwrite the current page.
    let cancelled = false
    const stopPolling = pollWhileProcessing(
      () => getPracticeStatus(practiceId),
      async (status) => {
        if (isProcessing(status)) return
        try {
          const detail = await getPractice(practiceId)
          if (cancelled) return
          setPractice(detail)
          const nextWindow = initialTimeWindow(detail)
          if (nextWindow) setTimeWindow(nextWindow)
        } catch (err) {
          if (cancelled) return
          console.error('Error loading finished practice:', err)
          setLoadError(err.message || 'Failed to load session')
        }
      },
      { onError: (err) => console.error('Error polling practice status:', err) },
    )
    return () => {
      cancelled = true
      stopPolling()
    }
  }, [practiceId, practiceStatus])

  // Client-side windowing over the full practice note list (see
  // api/client.js) instead of the old server-side windowed-notes fetch --
  // at the note counts this app deals with, filtering an already-fetched
  // array is simpler than adding pagination machinery.
  const sessionNotes = React.useMemo(() => {
    if (!practice) return []
    const startMs = timeWindow.start * MS_PER_SECOND
    const endMs = timeWindow.end * MS_PER_SECOND
    const padding = Math.max((endMs - startMs) * 0.1, 500)
    return practice.notes
      .filter((n) => n.end_time >= startMs - padding && n.start_time <= endMs + padding)
      .map((n) => ({ ...n, start_time: n.start_time / MS_PER_SECOND, end_time: n.end_time / MS_PER_SECOND }))
  }, [practice, timeWindow])

  // Playback covers the whole practice (seconds), so it keeps going past the
  // right edge of the visible window.
  const playbackNotes = React.useMemo(
    () =>
      (practice?.notes || []).map((n) => ({
        pitch: n.pitch,
        velocity: n.velocity,
        start_time: n.start_time / MS_PER_SECOND,
        end_time: n.end_time / MS_PER_SECOND,
      })),
    [practice],
  )

  const segmentRows = React.useMemo(() => {
    if (!practice) return []
    return practice.segments.map((seg) => {
      const ref = referenceById.get(seg.reference_id)
      const edit = segmentEdits[seg.segment_id]
      const resolvedTitle = ref?.title?.trim() || `Reference ${seg.reference_id}`
      const stats = seg.aggregate_stats
      return {
        id: seg.segment_id,
        segment_id: seg.segment_id,
        reference_id: seg.reference_id,
        title: resolvedTitle,
        startTime: edit?.startTime ?? seg.start_time / MS_PER_SECOND,
        endTime: edit?.endTime ?? seg.end_time / MS_PER_SECOND,
        confidence: seg.confidence_score,
        numNotes: stats?.note_count ?? null,
        accuracy: stats?.accuracy_percent ?? null,
        notesPerSecond: stats?.notes_per_second ?? null,
        alignmentCost: stats?.alignment_cost ?? null,
        timingError: stats?.avg_timing_error_ms ?? null,
        togetherness: stats?.avg_togetherness ?? null,
        dirty: Boolean(edit),
      }
    })
  }, [practice, referenceById, segmentEdits])

  const handleSegmentTimeUpdate = React.useCallback(
    (segmentId, field, value) => {
      setSegmentEdits((prev) => {
        const seg = practice?.segments.find((s) => s.segment_id === segmentId)
        if (!seg) return prev
        const current = prev[segmentId] || {
          startTime: seg.start_time / MS_PER_SECOND,
          endTime: seg.end_time / MS_PER_SECOND,
          referenceId: seg.reference_id,
        }
        return { ...prev, [segmentId]: { ...current, [field]: value } }
      })
    },
    [practice],
  )

  const handleAddSpan = async () => {
    if (!newSpan.referenceId || !newSpan.startTime || !newSpan.endTime) {
      return
    }
    setIsSaving(true)
    setSaveError(null)
    try {
      await addSegment(practiceId, {
        referenceId: newSpan.referenceId,
        startTime: parseFloat(newSpan.startTime) * MS_PER_SECOND,
        endTime: parseFloat(newSpan.endTime) * MS_PER_SECOND,
      })
      await reloadPractice()
      setAddSpanDialogOpen(false)
      setNewSpan({ referenceId: '', startTime: '', endTime: '' })
      setSaveSuccess(true)
    } catch (err) {
      console.error('Error adding segment:', err)
      setSaveError(err.message || 'Failed to add segment')
    } finally {
      setIsSaving(false)
    }
  }

  const handleDeleteSpan = React.useCallback(
    async (segmentId) => {
      setIsSaving(true)
      setSaveError(null)
      try {
        await deleteSegment(practiceId, segmentId)
        setSegmentEdits((prev) => {
          const next = { ...prev }
          delete next[segmentId]
          return next
        })
        await reloadPractice()
      } catch (err) {
        console.error('Error deleting segment:', err)
        setSaveError(err.message || 'Failed to delete segment')
      } finally {
        setIsSaving(false)
      }
    },
    [practiceId, reloadPractice],
  )

  const handleRowClick = React.useCallback(
    (params) => {
      const seg = params.row
      if (seg.startTime != null && seg.endTime != null) {
        const spanDuration = seg.endTime - seg.startTime
        const windowSize = Math.max(spanDuration * 1.5, 30)
        setTimeWindow({
          start: Math.max(0, seg.startTime - windowSize * 0.1),
          end: seg.startTime + windowSize,
        })
      }
    },
    [],
  )

  const handleRangeSelected = React.useCallback((selection) => {
    setPendingSelection(selection)
  }, [])

  const handleLabelSelection = React.useCallback(() => {
    if (!pendingSelection) return
    setNewSpan({
      referenceId: '',
      startTime: pendingSelection.start.toFixed(2),
      endTime: pendingSelection.end.toFixed(2),
    })
    setAddSpanDialogOpen(true)
    setPendingSelection(null)
  }, [pendingSelection])

  const memoizedSegments = React.useMemo(() => segmentRows, [segmentRows])
  const dirtyCount = React.useMemo(() => Object.keys(segmentEdits).length, [segmentEdits])

  const segmentColumns = React.useMemo(
    () => [
      {
        field: 'title',
        headerName: 'Segment Title',
        flex: 2,
        sortable: true,
        renderCell: (params) => (
          <Stack direction="row" spacing={1} alignItems="center">
            <Box sx={{ width: 12, height: 12, borderRadius: '2px', bgcolor: getSpanColor(params.row.reference_id) }} />
            <Typography variant="body2">
              {params.value}
              {params.row.dirty ? ' *' : ''}
            </Typography>
          </Stack>
        ),
      },
      {
        field: 'startTime',
        headerName: 'Start Time (s)',
        flex: 1,
        sortable: true,
        type: 'number',
        renderCell: (params) => (
          <EditableTimeCell value={params.value} onChange={handleSegmentTimeUpdate} rowId={params.row.segment_id} field="startTime" />
        ),
      },
      {
        field: 'endTime',
        headerName: 'End Time (s)',
        flex: 1,
        sortable: true,
        type: 'number',
        renderCell: (params) => (
          <EditableTimeCell value={params.value} onChange={handleSegmentTimeUpdate} rowId={params.row.segment_id} field="endTime" />
        ),
      },
      {
        field: 'confidence',
        headerName: 'Confidence',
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
        field: 'numNotes',
        headerName: 'Notes',
        flex: 0.7,
        sortable: true,
        type: 'number',
      },
      {
        field: 'accuracy',
        headerName: 'Accuracy (%)',
        flex: 1,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return `${value.toFixed(1)}%`
        },
      },
      {
        field: 'notesPerSecond',
        headerName: 'Notes/s',
        flex: 0.8,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(2)
        },
      },
      {
        field: 'alignmentCost',
        headerName: 'Alignment Cost',
        flex: 1,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(4)
        },
      },
      {
        field: 'timingError',
        headerName: 'Timing Err (ms)',
        flex: 1.2,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return Number(value).toFixed(1)
        },
      },
      {
        field: 'togetherness',
        headerName: 'Togetherness',
        flex: 1,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(3)
        },
      },
      {
        field: 'actions',
        headerName: 'Actions',
        flex: 1,
        sortable: false,
        renderCell: (params) => (
          <Stack direction="row" spacing={1}>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                navigate(`/sessions/${practiceId}/performances/${params.row.segment_id}`)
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
                handleDeleteSpan(params.row.segment_id)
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
    [handleSegmentTimeUpdate, handleDeleteSpan, navigate, practiceId],
  )

  const handleSaveChanges = async () => {
    const edits = Object.entries(segmentEdits)
    if (edits.length === 0) return

    setIsSaving(true)
    setSaveError(null)
    setSaveSuccess(false)

    try {
      // Per-segment updates, one call per segment that actually changed --
      // not a bulk replace of the whole list.
      await Promise.all(
        edits.map(([segmentId, edit]) =>
          updateSegment(practiceId, segmentId, {
            referenceId: edit.referenceId,
            startTime: edit.startTime * MS_PER_SECOND,
            endTime: edit.endTime * MS_PER_SECOND,
          }),
        ),
      )
      await reloadPractice()
      setSegmentEdits({})
      setSaveSuccess(true)
    } catch (err) {
      console.error('Error saving segments:', err)
      setSaveError(err.message || 'Failed to save segments')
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

  if (loadError) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{loadError}</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate('/')}>
          Back to Home
        </Button>
      </Box>
    )
  }

  const filename = practice?.filename || 'Unknown'
  const analysisPending = isProcessing(practice)
  const durationSec = (practice?.duration_ms || 100000) / MS_PER_SECOND

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate('/')}>
          Back to Home
        </Button>
        <Typography variant="h5">Session: {filename}</Typography>
      </Stack>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Playback
        </Typography>
        <SessionPlayback notes={playbackNotes} startAt={timeWindow.start} />
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Session Piano Roll
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Pan/zoom normally, or hold Shift and drag to select a time range for labeling.
        </Typography>

        <Box sx={{ mb: 2 }}>
          <GlobalMinimap
            durationSec={durationSec}
            spans={segmentRows}
            timeWindow={timeWindow}
            onTimeWindowChange={(start, end) => setTimeWindow({ start, end })}
          />
        </Box>

        <Box sx={{ height: 480, position: 'relative' }}>
          <SessionPianoRoll
            sessionNotes={sessionNotes}
            xRange={[timeWindow.start, timeWindow.end]}
            onXRangeChange={(range) => setTimeWindow({ start: range[0], end: range[1] })}
            onRangeSelected={handleRangeSelected}
          />
        </Box>

        {pendingSelection && (
          <Fab color="primary" variant="extended" onClick={handleLabelSelection} sx={{ position: 'fixed', bottom: 24, right: 24 }}>
            <LabelIcon sx={{ mr: 1 }} />
            Label Selection
          </Fab>
        )}
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
          <Box>
            <Typography variant="h6" gutterBottom>
              Detected Segments
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Click a row to snap the view. Edit times and Save to re-align just the changed segments.
            </Typography>
          </Box>
          <Stack direction="row" spacing={2}>
            <Button
              variant="outlined"
              color="primary"
              onClick={() => setAddSpanDialogOpen(true)}
              startIcon={<AddIcon />}
              disabled={analysisPending}
            >
              Add Segment
            </Button>
            {dirtyCount > 0 && (
              <Button
                variant="contained"
                color="primary"
                onClick={handleSaveChanges}
                disabled={isSaving}
                startIcon={isSaving ? <CircularProgress size={20} /> : null}
              >
                {isSaving ? 'Saving...' : `Save Changes (${dirtyCount})`}
              </Button>
            )}
          </Stack>
        </Stack>
        {practice?.source_file_missing && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            The source MIDI file for this practice is missing from the server, so the notes cannot be
            shown and segments cannot be edited or added.
          </Alert>
        )}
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
        {practice?.status === 'failed' && (
          <Alert severity="error" sx={{ mb: 2 }}>
            Analysis of this practice failed{practice.error_message ? `: ${practice.error_message}` : '.'} Delete
            the practice and upload the file again to retry.
          </Alert>
        )}
        {analysisPending ? (
          <Box sx={{ p: 3, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
            <CircularProgress />
            <Typography variant="body2" color="text.secondary">
              Analyzing this practice… segments will appear here when it finishes.
            </Typography>
          </Box>
        ) : segmentRows.length === 0 ? (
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
              initialState={{ sorting: { sortModel: [{ field: 'startTime', sort: 'asc' }] } }}
            />
          </Box>
        )}
      </Paper>

      <Dialog open={addSpanDialogOpen} onClose={() => setAddSpanDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Add New Segment</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              select
              label="Reference Piece"
              value={newSpan.referenceId}
              onChange={(e) => setNewSpan((prev) => ({ ...prev, referenceId: e.target.value }))}
              fullWidth
              required
            >
              {references.map((ref) => (
                <MenuItem key={ref.reference_id} value={ref.reference_id}>
                  {ref.title || `Reference ${ref.reference_id}`} {ref.composer ? `- ${ref.composer}` : ''}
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
              setNewSpan({ referenceId: '', startTime: '', endTime: '' })
            }}
          >
            Cancel
          </Button>
          <Button
            onClick={handleAddSpan}
            variant="contained"
            disabled={
              isSaving ||
              !newSpan.referenceId ||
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
