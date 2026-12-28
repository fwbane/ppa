import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Input,
  Alert,
  CircularProgress,
  IconButton,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
} from '@mui/material'
import { DataGrid } from '@mui/x-data-grid'
import AddIcon from '@mui/icons-material/Add'
import UploadFileIcon from '@mui/icons-material/UploadFile'
import VisibilityIcon from '@mui/icons-material/Visibility'
import { useQuery } from '@tanstack/react-query'
import { listReferences, updateReference, uploadReference, uploadReferenceBatch } from './api/client'

const fetchReferences = async () => {
  const { items } = await listReferences({ limit: 200 })
  return items
}

const ReferenceLibraryPage = () => {
  const navigate = useNavigate()
  const {
    data: references = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['references-raw'],
    queryFn: fetchReferences,
  })

  const [editedReferences, setEditedReferences] = React.useState({})
  const [isSaving, setIsSaving] = React.useState(false)
  const [saveError, setSaveError] = React.useState(null)
  const [saveSuccess, setSaveSuccess] = React.useState(false)

  // Add-file and batch-upload dialogs
  const [addFileDialogOpen, setAddFileDialogOpen] = React.useState(false)
  const [batchDialogOpen, setBatchDialogOpen] = React.useState(false)
  const [isAddingFile, setIsAddingFile] = React.useState(false)
  const [isBatchUploading, setIsBatchUploading] = React.useState(false)
  const [addError, setAddError] = React.useState(null)
  const [addSuccess, setAddSuccess] = React.useState(false)
  const [fileFormData, setFileFormData] = React.useState({ file: null, title: '', composer: '' })
  const [batchFiles, setBatchFiles] = React.useState([])

  // Initialize edited references when data loads
  React.useEffect(() => {
    if (references.length > 0) {
      const initialEdited = {}
      references.forEach((ref) => {
        initialEdited[ref.reference_id] = {
          title: ref.title || '',
          composer: ref.composer || '',
        }
      })
      setEditedReferences(initialEdited)
    }
  }, [references])

  const handleFieldChange = React.useCallback((refId, field, value) => {
    setEditedReferences((prev) => ({
      ...prev,
      [refId]: {
        ...prev[refId],
        [field]: value,
      },
    }))
  }, [])

  const handleTitleClick = React.useCallback(
    (refId) => {
      navigate(`/reference/${refId}`)
    },
    [navigate],
  )

  const handleSave = async () => {
    setIsSaving(true)
    setSaveError(null)
    setSaveSuccess(false)

    try {
      const updates = []
      for (const refId in editedReferences) {
        const edited = editedReferences[refId]
        const original = references.find((r) => r.reference_id === refId)
        if (!original) continue

        const hasChanges = edited.title !== (original.title || '') || edited.composer !== (original.composer || '')
        if (hasChanges) {
          updates.push({ refId, title: edited.title, composer: edited.composer })
        }
      }

      if (updates.length === 0) {
        setSaveSuccess(true)
        setTimeout(() => setSaveSuccess(false), 2000)
        return
      }

      await Promise.all(updates.map((update) => updateReference(update.refId, { title: update.title, composer: update.composer })))

      setSaveSuccess(true)
      setTimeout(() => setSaveSuccess(false), 3000)
      refetch()
    } catch (err) {
      console.error('Error saving references:', err)
      setSaveError(err.message || 'Failed to save references')
    } finally {
      setIsSaving(false)
    }
  }

  const handleAddFile = async () => {
    if (!fileFormData.file) {
      setAddError('Please select a file')
      return
    }

    setIsAddingFile(true)
    setAddError(null)
    setAddSuccess(false)

    try {
      await uploadReference(fileFormData.file, { title: fileFormData.title, composer: fileFormData.composer })
      setAddSuccess(true)
      setTimeout(() => {
        setAddSuccess(false)
        setAddFileDialogOpen(false)
        setFileFormData({ file: null, title: '', composer: '' })
      }, 2000)
      refetch()
    } catch (err) {
      console.error('Error adding file:', err)
      setAddError(err.message || 'Failed to add file')
    } finally {
      setIsAddingFile(false)
    }
  }

  const handleBatchUpload = async () => {
    if (batchFiles.length === 0) {
      setAddError('Please select at least one file')
      return
    }

    setIsBatchUploading(true)
    setAddError(null)
    setAddSuccess(false)

    try {
      const result = await uploadReferenceBatch(batchFiles)
      setAddSuccess(true)
      setAddError(
        result.failed_count > 0
          ? `${result.ingested_count} ingested, ${result.duplicate_count} duplicate, ${result.failed_count} failed.`
          : null,
      )
      setTimeout(() => {
        setAddSuccess(false)
        setBatchDialogOpen(false)
        setBatchFiles([])
      }, 2500)
      refetch()
    } catch (err) {
      console.error('Error uploading batch:', err)
      setAddError(err.message || 'Failed to upload files')
    } finally {
      setIsBatchUploading(false)
    }
  }

  const handleFileChange = (e) => {
    const file = e.target.files[0]
    if (file) {
      setFileFormData((prev) => ({
        ...prev,
        file,
        title: prev.title || file.name.replace(/\.(mid|midi)$/i, ''),
      }))
    }
  }

  const columns = React.useMemo(
    () => [
      {
        field: 'title',
        headerName: 'Title',
        flex: 2,
        sortable: true,
        renderCell: (params) => {
          const refId = params.row.id
          const edited = editedReferences[refId]
          return (
            <Input
              value={edited?.title || params.row.title || ''}
              onChange={(e) => handleFieldChange(refId, 'title', e.target.value)}
              onClick={(e) => e.stopPropagation()}
              onFocus={(e) => e.stopPropagation()}
              sx={{ width: '100%', '& .MuiInput-input': { cursor: 'text' } }}
              inputProps={{ style: { cursor: 'text' } }}
            />
          )
        },
      },
      {
        field: 'composer',
        headerName: 'Composer',
        flex: 1.5,
        sortable: true,
        renderCell: (params) => {
          const refId = params.row.id
          const edited = editedReferences[refId]
          return (
            <Input
              value={edited?.composer || params.row.composer || ''}
              onChange={(e) => handleFieldChange(refId, 'composer', e.target.value)}
              onClick={(e) => e.stopPropagation()}
              onFocus={(e) => e.stopPropagation()}
              sx={{ width: '100%' }}
            />
          )
        },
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
        field: 'times_performed',
        headerName: 'Times Performed',
        flex: 1,
        sortable: true,
        type: 'number',
      },
      {
        field: 'filename',
        headerName: 'Filename',
        flex: 2,
        sortable: true,
      },
      {
        field: 'actions',
        headerName: 'Actions',
        flex: 0.5,
        sortable: false,
        renderCell: (params) => (
          <IconButton
            size="small"
            onClick={(e) => {
              e.stopPropagation()
              handleTitleClick(params.row.id)
            }}
            aria-label="View reference details"
            color="primary"
          >
            <VisibilityIcon fontSize="small" />
          </IconButton>
        ),
      },
    ],
    [editedReferences, handleFieldChange, handleTitleClick],
  )

  const rows = React.useMemo(
    () =>
      references.map((ref) => ({
        id: ref.reference_id,
        title: ref.title || '',
        composer: ref.composer || '',
        filename: ref.filename || '',
        accuracy_percent: ref.accuracy_percent,
        notes_per_second: ref.notes_per_second,
        alignment_cost: ref.alignment_cost,
        avg_timing_error_ms: ref.avg_timing_error_ms,
        avg_togetherness: ref.avg_togetherness,
        times_performed: ref.times_performed || 0,
      })),
    [references],
  )

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
        <CircularProgress />
        <Typography variant="body1" color="text.secondary" sx={{ ml: 2 }}>
          Loading references...
        </Typography>
      </Box>
    )
  }

  if (isError) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error?.message || 'Failed to load references.'}</Alert>
      </Box>
    )
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3, width: '100%', maxWidth: 'none' }}>
      <Paper elevation={3} sx={{ p: 3, width: '100%' }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}>
          <Box>
            <Typography variant="h5">Reference Library</Typography>
            <Typography variant="body2" color="text.secondary">
              Edit metadata directly in the table or open a reference to view details.
            </Typography>
          </Box>
          <Stack direction="row" spacing={2}>
            <Button variant="outlined" color="primary" onClick={() => setAddFileDialogOpen(true)} startIcon={<AddIcon />}>
              Add File
            </Button>
            <Button variant="outlined" color="primary" onClick={() => setBatchDialogOpen(true)} startIcon={<UploadFileIcon />}>
              Add Multiple Files
            </Button>
            <Button
              variant="contained"
              color="primary"
              onClick={handleSave}
              disabled={isSaving || Object.keys(editedReferences).length === 0}
              startIcon={isSaving ? <CircularProgress size={20} /> : null}
            >
              {isSaving ? 'Saving...' : 'Save Changes'}
            </Button>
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

        {(addError || addSuccess) && (
          <Alert
            severity={addSuccess && !addError ? 'success' : 'error'}
            sx={{ mb: 2 }}
            onClose={() => {
              setAddError(null)
              setAddSuccess(false)
            }}
          >
            {addError || 'Operation completed successfully!'}
          </Alert>
        )}

        <Box sx={{ height: 500, width: '100%' }}>
          <DataGrid
            rows={rows}
            columns={columns}
            disableRowSelectionOnClick
            sortingOrder={['asc', 'desc']}
            initialState={{ sorting: { sortModel: [{ field: 'title', sort: 'asc' }] } }}
            sx={{ width: '100%' }}
          />
        </Box>
      </Paper>

      {/* Add File Dialog */}
      <Dialog open={addFileDialogOpen} onClose={() => setAddFileDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Add New Reference File</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              type="file"
              label="MIDI File"
              InputLabelProps={{ shrink: true }}
              inputProps={{ accept: '.mid,.midi,.musicxml,.xml,.mxl' }}
              onChange={handleFileChange}
              fullWidth
            />
            <TextField
              label="Title"
              value={fileFormData.title}
              onChange={(e) => setFileFormData((prev) => ({ ...prev, title: e.target.value }))}
              fullWidth
              placeholder="Auto-filled from filename if not provided"
            />
            <TextField
              label="Composer"
              value={fileFormData.composer}
              onChange={(e) => setFileFormData((prev) => ({ ...prev, composer: e.target.value }))}
              fullWidth
            />
            {addError && (
              <Alert severity="error" onClose={() => setAddError(null)}>
                {addError}
              </Alert>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button
            onClick={() => {
              setAddFileDialogOpen(false)
              setFileFormData({ file: null, title: '', composer: '' })
              setAddError(null)
            }}
          >
            Cancel
          </Button>
          <Button onClick={handleAddFile} variant="contained" disabled={isAddingFile || !fileFormData.file} startIcon={isAddingFile ? <CircularProgress size={20} /> : null}>
            {isAddingFile ? 'Adding...' : 'Add File'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Add Multiple Files Dialog (replaces the old server-filesystem directory scan --
          the batch upload endpoint is the browser-native equivalent). */}
      <Dialog open={batchDialogOpen} onClose={() => setBatchDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Add Multiple Reference Files</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              type="file"
              label="MIDI Files"
              InputLabelProps={{ shrink: true }}
              inputProps={{ accept: '.mid,.midi,.musicxml,.xml,.mxl', multiple: true }}
              onChange={(e) => setBatchFiles(Array.from(e.target.files || []))}
              fullWidth
              helperText={batchFiles.length > 0 ? `${batchFiles.length} file(s) selected` : 'Select all the MIDI files to add at once'}
            />
            {addError && (
              <Alert severity="error" onClose={() => setAddError(null)}>
                {addError}
              </Alert>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button
            onClick={() => {
              setBatchDialogOpen(false)
              setBatchFiles([])
              setAddError(null)
            }}
          >
            Cancel
          </Button>
          <Button
            onClick={handleBatchUpload}
            variant="contained"
            disabled={isBatchUploading || batchFiles.length === 0}
            startIcon={isBatchUploading ? <CircularProgress size={20} /> : null}
          >
            {isBatchUploading ? 'Uploading...' : 'Upload'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

export default ReferenceLibraryPage
