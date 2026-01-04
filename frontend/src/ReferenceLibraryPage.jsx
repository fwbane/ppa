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
import FolderIcon from '@mui/icons-material/Folder'
import VisibilityIcon from '@mui/icons-material/Visibility'
import { useQuery } from '@tanstack/react-query'

const fetchRawReferences = async () => {
  const response = await fetch('/api/v1/references?include_stats=true')

  if (!response.ok) {
    throw new Error(`Failed to fetch references: ${response.statusText}`)
  }

  const data = await response.json()
  return data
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
    queryFn: fetchRawReferences,
  })

  const [editedReferences, setEditedReferences] = React.useState({})
  const [isSaving, setIsSaving] = React.useState(false)
  const [saveError, setSaveError] = React.useState(null)
  const [saveSuccess, setSaveSuccess] = React.useState(false)
  
  // Add file/directory dialogs
  const [addFileDialogOpen, setAddFileDialogOpen] = React.useState(false)
  const [addDirectoryDialogOpen, setAddDirectoryDialogOpen] = React.useState(false)
  const [isAddingFile, setIsAddingFile] = React.useState(false)
  const [isAddingDirectory, setIsAddingDirectory] = React.useState(false)
  const [addError, setAddError] = React.useState(null)
  const [addSuccess, setAddSuccess] = React.useState(false)
  const [fileFormData, setFileFormData] = React.useState({
    file: null,
    title: '',
    composer: '',
    performer: '',
  })
  const [directoryPath, setDirectoryPath] = React.useState('')

  // Initialize edited references when data loads
  React.useEffect(() => {
    if (references.length > 0) {
      const initialEdited = {}
      references.forEach((ref) => {
        initialEdited[ref.id] = {
          title: ref.title || '',
          composer: ref.composer || '',
          performer: ref.performer || '',
        }
      })
      setEditedReferences(initialEdited)
    }
  }, [references])

  // Editable fields configuration - easily extensible
  const editableFields = [
    { field: 'title', headerName: 'Title', flex: 2, required: true },
    { field: 'composer', headerName: 'Composer', flex: 1.5 },
    { field: 'performer', headerName: 'Performer', flex: 1.5 },
  ]

  const handleFieldChange = React.useCallback((refId, field, value) => {
    setEditedReferences((prev) => ({
      ...prev,
      [refId]: {
        ...prev[refId],
        [field]: value,
      },
    }))
  }, [])

  const handleTitleClick = (refId) => {
    navigate(`/reference/${refId}`)
  }

  const handleSave = async () => {
    setIsSaving(true)
    setSaveError(null)
    setSaveSuccess(false)

    try {
      // Collect all changes
      const updates = []
      for (const refId in editedReferences) {
        const edited = editedReferences[refId]
        const original = references.find((r) => r.id === parseInt(refId))
        
        if (!original) continue

        // Check if any field changed
        const hasChanges =
          edited.title !== (original.title || '') ||
          edited.composer !== (original.composer || '') ||
          edited.performer !== (original.performer || '')

        if (hasChanges) {
          updates.push({
            refId: parseInt(refId),
            title: edited.title,
            composer: edited.composer,
            performer: edited.performer,
          })
        }
      }

      if (updates.length === 0) {
        setSaveSuccess(true)
        setTimeout(() => setSaveSuccess(false), 2000)
        return
      }

      // Save all updates
      const updatePromises = updates.map((update) =>
        fetch(`/api/v1/references/${update.refId}`, {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            title: update.title || null,
            composer: update.composer || null,
            performer: update.performer || null,
          }),
        }).then((response) => {
          if (!response.ok) {
            const errorData = response.json().catch(() => ({ detail: response.statusText }))
            throw new Error(`Failed to update reference ${update.refId}`)
          }
          return response.json()
        })
      )

      await Promise.all(updatePromises)

      setSaveSuccess(true)
      setTimeout(() => setSaveSuccess(false), 3000)
      
      // Refetch references to get updated data
      refetch()
    } catch (error) {
      console.error('Error saving references:', error)
      setSaveError(error.message || 'Failed to save references')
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
      const formData = new FormData()
      formData.append('file', fileFormData.file)
      if (fileFormData.title) formData.append('title', fileFormData.title)
      if (fileFormData.composer) formData.append('composer', fileFormData.composer)
      if (fileFormData.performer) formData.append('performer', fileFormData.performer)

      const response = await fetch('/api/v1/references', {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: response.statusText }))
        throw new Error(errorData.detail || 'Failed to add reference')
      }

      const result = await response.json()
      setAddSuccess(true)
      setTimeout(() => {
        setAddSuccess(false)
        setAddFileDialogOpen(false)
        setFileFormData({ file: null, title: '', composer: '', performer: '' })
      }, 2000)

      // Refetch references to get updated data
      refetch()
    } catch (error) {
      console.error('Error adding file:', error)
      setAddError(error.message || 'Failed to add file')
    } finally {
      setIsAddingFile(false)
    }
  }

  const handleAddDirectory = async () => {
    if (!directoryPath.trim()) {
      setAddError('Please enter a directory path')
      return
    }

    setIsAddingDirectory(true)
    setAddError(null)
    setAddSuccess(false)

    try {
      const response = await fetch('/api/v1/references/scan-directory', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ directory_path: directoryPath.trim() }),
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: response.statusText }))
        throw new Error(errorData.detail || 'Failed to scan directory')
      }

      const result = await response.json()
      setAddSuccess(true)
      setTimeout(() => {
        setAddSuccess(false)
        setAddDirectoryDialogOpen(false)
        setDirectoryPath('')
      }, 2000)

      // Refetch references to get updated data
      refetch()
    } catch (error) {
      console.error('Error adding directory:', error)
      setAddError(error.message || 'Failed to scan directory')
    } finally {
      setIsAddingDirectory(false)
    }
  }

  const handleFileChange = (e) => {
    const file = e.target.files[0]
    if (file) {
      setFileFormData((prev) => ({
        ...prev,
        file: file,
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
              sx={{
                width: '100%',
                '& .MuiInput-input': {
                  cursor: 'text',
                },
              }}
              inputProps={{
                style: { cursor: 'text' },
              }}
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
        field: 'performer',
        headerName: 'Performer',
        flex: 1.5,
        sortable: true,
        renderCell: (params) => {
          const refId = params.row.id
          const edited = editedReferences[refId]
          return (
            <Input
              value={edited?.performer || params.row.performer || ''}
              onChange={(e) => handleFieldChange(refId, 'performer', e.target.value)}
              onClick={(e) => e.stopPropagation()}
              onFocus={(e) => e.stopPropagation()}
              sx={{ width: '100%' }}
            />
          )
        },
      },
      {
        field: 'avg_accuracy',
        headerName: 'Accuracy (%)',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return `${value.toFixed(1)}%`
        },
      },
      {
        field: 'avg_notes_per_second',
        headerName: 'Notes/s',
        flex: 0.8,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(2)
        },
      },
      {
        field: 'avg_normalized_dtw_cost',
        headerName: 'Norm. Cost',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(4)
        },
      },
      {
        field: 'avg_timing_error',
        headerName: 'Timing Err (ms)',
        flex: 1.2,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return (Number(value) * 1000).toFixed(1)
        },
      },
      {
        field: 'avg_togetherness_score',
        headerName: 'Togetherness',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null) return 'N/A'
          return value.toFixed(3)
        },
      },
      {
        field: 'total_practice_count',
        headerName: 'Times Performed',
        flex: 1,
        sortable: true,
        editable: false,
        type: 'number',
        valueFormatter: (params) => {
          const value = params?.value !== undefined ? params.value : params
          if (value == null || value === 0) return '0'
          return value.toString()
        },
      },
      {
        field: 'filename',
        headerName: 'Filename',
        flex: 2,
        sortable: true,
        editable: false,
      },
      {
        field: 'actions',
        headerName: 'Actions',
        flex: 0.5,
        sortable: false,
        editable: false,
        renderCell: (params) => {
          const refId = params.row.id
          return (
            <Stack direction="row" spacing={1}>
              <IconButton
                size="small"
                onClick={(e) => {
                  e.stopPropagation()
                  handleTitleClick(refId)
                }}
                aria-label="View reference details"
                color="primary"
              >
                <VisibilityIcon fontSize="small" />
              </IconButton>
            </Stack>
          )
        },
      },
    ],
    [editedReferences, handleFieldChange],
  )

  // Transform references for DataGrid
  const rows = React.useMemo(() => {
    return references.map((ref) => ({
      id: ref.id,
      title: ref.title || '',
      composer: ref.composer || '',
      performer: ref.performer || '',
      filename: ref.filename || '',
      avg_accuracy: ref.avg_accuracy,
      avg_notes_per_second: ref.avg_notes_per_second,
      avg_normalized_dtw_cost: ref.avg_normalized_dtw_cost,
      avg_timing_error: ref.avg_timing_error,
      avg_togetherness_score: ref.avg_togetherness_score,
      total_practice_count: ref.total_practice_count || 0,
    }))
  }, [references])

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
        <Alert severity="error">
          {error?.message || 'Failed to load references.'}
        </Alert>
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
            <Button
              variant="outlined"
              color="primary"
              onClick={() => setAddFileDialogOpen(true)}
              startIcon={<AddIcon />}
            >
              Add File
            </Button>
            <Button
              variant="outlined"
              color="primary"
              onClick={() => setAddDirectoryDialogOpen(true)}
              startIcon={<FolderIcon />}
            >
              Add Directory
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
            severity={addSuccess ? 'success' : 'error'}
            sx={{ mb: 2 }}
            onClose={() => {
              setAddError(null)
              setAddSuccess(false)
            }}
          >
            {addSuccess ? 'Operation completed successfully!' : addError}
          </Alert>
        )}

        <Box sx={{ height: 500, width: '100%' }}>
          <DataGrid
            rows={rows}
            columns={columns}
            disableRowSelectionOnClick
            sortingOrder={['asc', 'desc']}
            initialState={{
              sorting: {
                sortModel: [{ field: 'title', sort: 'asc' }],
              },
            }}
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
              inputProps={{ accept: '.mid,.midi' }}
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
            <TextField
              label="Performer"
              value={fileFormData.performer}
              onChange={(e) => setFileFormData((prev) => ({ ...prev, performer: e.target.value }))}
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
          <Button onClick={() => {
            setAddFileDialogOpen(false)
            setFileFormData({ file: null, title: '', composer: '', performer: '' })
            setAddError(null)
          }}>
            Cancel
          </Button>
          <Button
            onClick={handleAddFile}
            variant="contained"
            disabled={isAddingFile || !fileFormData.file}
            startIcon={isAddingFile ? <CircularProgress size={20} /> : null}
          >
            {isAddingFile ? 'Adding...' : 'Add File'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Add Directory Dialog */}
      <Dialog open={addDirectoryDialogOpen} onClose={() => setAddDirectoryDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Add Directory of References</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              label="Directory Path"
              value={directoryPath}
              onChange={(e) => setDirectoryPath(e.target.value)}
              fullWidth
              placeholder="Enter the full path to the directory"
              helperText="All MIDI files (.mid, .midi) in this directory will be added to the library"
            />
            {addError && (
              <Alert severity="error" onClose={() => setAddError(null)}>
                {addError}
              </Alert>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => {
            setAddDirectoryDialogOpen(false)
            setDirectoryPath('')
            setAddError(null)
          }}>
            Cancel
          </Button>
          <Button
            onClick={handleAddDirectory}
            variant="contained"
            disabled={isAddingDirectory || !directoryPath.trim()}
            startIcon={isAddingDirectory ? <CircularProgress size={20} /> : null}
          >
            {isAddingDirectory ? 'Scanning...' : 'Scan Directory'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

export default ReferenceLibraryPage

