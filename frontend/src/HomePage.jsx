import * as React from 'react'
import { Box, Grid, Paper, Typography, CircularProgress, Alert } from '@mui/material'
import { useNavigate } from 'react-router-dom'
import FileUploader from './FileUploader.jsx'
import FileTable from './FileTable.jsx'
import { usePractices } from './hooks/usePractices'
import { useReferences } from './hooks/useReferences'

/**
 * HomePage layout:
 * - Left column (40% width) split vertically:
 *   - Top Left (20%)
 *   - Bottom Left (20%)
 * - Right column (60% width) for upload area.
 */
const HomePage = () => {
  const navigate = useNavigate()
  const [selectedFile, setSelectedFile] = React.useState(null)
  const [isUploading, setIsUploading] = React.useState(false)
  const [uploadError, setUploadError] = React.useState(null)

  const handleFileSelected = (file) => {
    setSelectedFile(file)
    setUploadError(null)
  }

  const handleAnalyze = async (file) => {
    if (!file) {
      return
    }

    setIsUploading(true)
    setUploadError(null)

    try {
      // Create FormData to upload the file
      const formData = new FormData()
      formData.append('file', file)

      // Upload file to backend
      const response = await fetch('/api/v1/sessions', {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({ detail: response.statusText }))
        throw new Error(errorData.detail || `Upload failed: ${response.statusText}`)
      }

      const data = await response.json()
      const sessionId = data.session_id ?? data.id

      if (!sessionId) {
        throw new Error('No session ID returned from server')
      }

      // Navigate to session page
      navigate(`/sessions/${sessionId}`)
    } catch (error) {
      console.error('Error uploading file:', error)
      setUploadError(error.message || 'Failed to upload and analyze file')
    } finally {
      setIsUploading(false)
    }
  }

  const {
    data: practices = [],
    isLoading: isPracticesLoading,
    isError: isPracticesError,
    error: practicesError,
  } = usePractices()

  const {
    data: references = [],
    isLoading: isReferencesLoading,
    isError: isReferencesError,
    error: referencesError,
  } = useReferences()

  const handlePreviousPracticeClick = (row) => {
    if (row?.id !== undefined && row?.id !== null) {
      navigate(`/sessions/${row.id}`)
    }
  }

  const goToReferenceLibrary = () => navigate('/reference-library')

  const handleReferenceClick = (row) => {
    if (row?.id) {
      // Extract numeric ID from 'ref-{id}' format
      const referenceId = row.id.replace('ref-', '')
      navigate(`/reference/${referenceId}`)
    }
  }

  return (
    <Box
      sx={{
        flexGrow: 1,
        height: 'calc(100vh - 64px)', // adjust for AppBar height
        p: 2,
      }}
    >
      <Grid container spacing={2} sx={{ height: '100%' }}>
        {/* Left column: 40% (using 5/12 ≈ 41.7%) */}
        <Grid item xs={12} md={5} sx={{ height: '100%' }}>
          <Grid
            container
            direction="column"
            spacing={2}
            sx={{ height: '100%' }}
          >
            {/* Top Left (20%) */}
            <Grid item sx={{ flex: 1 }}>
              <Paper
                elevation={3}
                sx={{
                  height: '100%',
                  p: 2,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'center',
                }}
              >
                <Typography
                  variant="h6"
                  gutterBottom
                  sx={{ cursor: 'pointer', display: 'inline-flex', alignItems: 'center' }}
                  tabIndex={0}
                  role="link"
                  onClick={goToReferenceLibrary}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      goToReferenceLibrary()
                    }
                  }}
                >
                  Reference Library
                </Typography>
                {isReferencesLoading && (
                  <Typography variant="body2" color="text.secondary">
                    Loading references...
                  </Typography>
                )}
                {isReferencesError && (
                  <Typography variant="body2" color="error">
                    {referencesError?.message || 'Failed to load references.'}
                  </Typography>
                )}
                {!isReferencesLoading && !isReferencesError && (
                  <FileTable
                    data={references}
                    onRowClick={handleReferenceClick}
                  />
                )}
              </Paper>
            </Grid>

            {/* Bottom Left (20%) */}
            <Grid item sx={{ flex: 1 }}>
              <Paper
                elevation={3}
                sx={{
                  height: '100%',
                  p: 2,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'center',
                }}
              >
                <Typography variant="h6" gutterBottom>
                  Previous Practices
                </Typography>
                {isPracticesLoading && (
                  <Typography variant="body2" color="text.secondary">
                    Loading practices...
                  </Typography>
                )}
                {isPracticesError && (
                  <Typography variant="body2" color="error">
                    {practicesError?.message || 'Failed to load practices.'}
                  </Typography>
                )}
                {!isPracticesLoading && !isPracticesError && (
                  <FileTable
                    data={practices}
                    onRowClick={handlePreviousPracticeClick}
                  />
                )}
              </Paper>
            </Grid>
          </Grid>
        </Grid>

        {/* Right column: 60% (using 7/12 ≈ 58.3%) for upload area */}
        <Grid item xs={12} md={7} sx={{ height: '100%' }}>
          <Paper
            elevation={3}
            sx={{
              height: '100%',
              p: 3,
              display: 'flex',
              flexDirection: 'column',
              justifyContent: 'flex-start',
              alignItems: 'center',
              gap: 2,
            }}
          >
            <Typography variant="h5" gutterBottom>
              Upload Area
            </Typography>
            <Typography variant="body1" color="text.secondary" align="center">
              This section will host the upload widget for practice recordings,
              along with any related controls or status indicators.
            </Typography>
            {uploadError && (
              <Alert severity="error" sx={{ width: '100%', maxWidth: 600 }}>
                {uploadError}
              </Alert>
            )}
            {isUploading && (
              <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
                <CircularProgress />
                <Typography variant="body2" color="text.secondary">
                  Uploading and analyzing file...
                </Typography>
              </Box>
            )}
            <FileUploader
              onFileSelected={handleFileSelected}
              onAnalyze={handleAnalyze}
              disabled={isUploading}
            />
          </Paper>
        </Grid>
      </Grid>
    </Box>
  )
}

export default HomePage


