import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Alert,
  CircularProgress,
  IconButton,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogContentText,
  DialogActions,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import VisibilityIcon from '@mui/icons-material/Visibility'
import DeleteIcon from '@mui/icons-material/Delete'
import { useQuery } from '@tanstack/react-query'
import { listPractices, deletePractice } from './api/client'
import { formatPracticeStatus, listRefetchInterval } from './practiceStatus.js'

const fetchPractices = async () => {
  const { items } = await listPractices({ limit: 200 })
  return items
}

const formatDuration = (durationMs) => {
  if (durationMs == null) return 'N/A'
  const totalSeconds = Math.round(durationMs / 1000)
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${minutes}:${String(seconds).padStart(2, '0')}`
}

const PracticeLibraryPage = () => {
  const navigate = useNavigate()
  const {
    data: practices = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['practices-raw'],
    queryFn: fetchPractices,
    // Keep the status column live while an upload is being analyzed.
    refetchInterval: (query) => listRefetchInterval(query.state.data),
  })

  const [deleteTarget, setDeleteTarget] = React.useState(null)
  const [isDeleting, setIsDeleting] = React.useState(false)
  const [deleteError, setDeleteError] = React.useState(null)

  const handleViewClick = React.useCallback(
    (practiceId) => {
      navigate(`/sessions/${practiceId}`)
    },
    [navigate],
  )

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    setIsDeleting(true)
    setDeleteError(null)
    try {
      await deletePractice(deleteTarget.id)
      setDeleteTarget(null)
      refetch()
    } catch (err) {
      console.error('Error deleting practice:', err)
      setDeleteError(err.message || 'Failed to delete practice')
    } finally {
      setIsDeleting(false)
    }
  }

  const columns = React.useMemo(
    () => [
      {
        field: 'filename',
        headerName: 'Filename',
        flex: 2,
        sortable: true,
      },
      {
        field: 'performed_at',
        headerName: 'Date',
        flex: 1,
        sortable: true,
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (!value) return 'N/A'
          return new Date(value).toLocaleDateString()
        },
      },
      {
        field: 'status',
        headerName: 'Status',
        flex: 0.8,
        sortable: true,
        valueFormatter: (params) => formatPracticeStatus(params?.value !== undefined ? params.value : params),
      },
      {
        field: 'duration_ms',
        headerName: 'Duration',
        flex: 0.8,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          return formatDuration(value)
        },
      },
      {
        field: 'note_count',
        headerName: 'Notes',
        flex: 0.7,
        sortable: true,
        type: 'number',
      },
      {
        field: 'detected_references_count',
        headerName: 'References',
        flex: 0.9,
        sortable: true,
        type: 'number',
      },
      {
        field: 'accuracy_percent',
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
        field: 'notes_per_second',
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
        field: 'alignment_cost',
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
        field: 'avg_timing_error_ms',
        headerName: 'Timing Err (ms)',
        flex: 1.1,
        sortable: true,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return Number(value).toFixed(1)
        },
      },
      {
        field: 'avg_togetherness',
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
        flex: 0.8,
        sortable: false,
        renderCell: (params) => (
          <Stack direction="row" spacing={0.5}>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                handleViewClick(params.row.id)
              }}
              aria-label="View practice details"
              color="primary"
            >
              <VisibilityIcon fontSize="small" />
            </IconButton>
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation()
                setDeleteTarget({ id: params.row.id, filename: params.row.filename })
              }}
              aria-label="Delete practice"
              color="error"
            >
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Stack>
        ),
      },
    ],
    [handleViewClick],
  )

  const rows = React.useMemo(
    () =>
      practices.map((practice) => ({
        id: practice.practice_id,
        filename: practice.filename || '',
        performed_at: practice.performed_at,
        duration_ms: practice.duration_ms,
        note_count: practice.note_count || 0,
        detected_references_count: practice.detected_references_count || 0,
        accuracy_percent: practice.accuracy_percent,
        notes_per_second: practice.notes_per_second,
        alignment_cost: practice.alignment_cost,
        avg_timing_error_ms: practice.avg_timing_error_ms,
        avg_togetherness: practice.avg_togetherness,
        status: practice.status ?? 'ready',
      })),
    [practices],
  )

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
        <CircularProgress />
        <Typography variant="body1" color="text.secondary" sx={{ ml: 2 }}>
          Loading practices...
        </Typography>
      </Box>
    )
  }

  if (isError) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error?.message || 'Failed to load practices.'}</Alert>
      </Box>
    )
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3, width: '100%', maxWidth: 'none' }}>
      <Paper elevation={3} sx={{ p: 3, width: '100%' }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
          <Box>
            <Typography variant="h5">Practice Library</Typography>
            <Typography variant="body2" color="text.secondary">
              Review statistics for every uploaded practice, or delete ones you no longer need.
            </Typography>
          </Box>
        </Stack>

        {deleteError && (
          <Alert severity="error" sx={{ mb: 2 }} onClose={() => setDeleteError(null)}>
            {deleteError}
          </Alert>
        )}

        <Box sx={{ height: 600, width: '100%' }}>
          <DataGrid
            rows={rows}
            columns={columns}
            disableRowSelectionOnClick
            sortingOrder={['asc', 'desc']}
            initialState={{ sorting: { sortModel: [{ field: 'performed_at', sort: 'desc' }] } }}
            sx={{ width: '100%' }}
          />
        </Box>
      </Paper>

      <Dialog open={Boolean(deleteTarget)} onClose={() => setDeleteTarget(null)}>
        <DialogTitle>Delete Practice</DialogTitle>
        <DialogContent>
          <DialogContentText>
            Are you sure you want to delete "{deleteTarget?.filename}"? This will permanently remove the practice and
            all of its segments and performance data.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteTarget(null)} disabled={isDeleting}>
            Cancel
          </Button>
          <Button
            onClick={handleConfirmDelete}
            variant="contained"
            color="error"
            disabled={isDeleting}
            startIcon={isDeleting ? <CircularProgress size={20} /> : null}
          >
            {isDeleting ? 'Deleting...' : 'Delete'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

export default PracticeLibraryPage
