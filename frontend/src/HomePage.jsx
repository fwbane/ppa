import * as React from 'react'
import { Box, Grid, Paper, Typography, CircularProgress, Alert } from '@mui/material'
import { useNavigate } from 'react-router-dom'
import FileUploader from './FileUploader.jsx'
import FileTable from './FileTable.jsx'
import HistoricalLineChart from './HistoricalLineChart.jsx'
import { usePractices } from './hooks/usePractices'
import { useReferences } from './hooks/useReferences'
import { uploadPractice } from './api/client'
import { formatPracticeStatus } from './practiceStatus.js'

const REFERENCE_SECOND_COLUMN = {
  field: 'mostRecentAccuracy',
  headerName: 'Most Recent Accuracy',
  flex: 1,
  sortable: true,
  type: 'number',
  valueFormatter: (params) => {
    const value = params?.value !== undefined ? params.value : params
    if (value == null) return 'N/A'
    return `${value.toFixed(1)}%`
  },
}

const REFERENCE_COLUMNS = [
  { field: 'timesPlayed', headerName: 'Times Played', flex: 1, sortable: true, type: 'number' },
]

const PRACTICE_COLUMNS = [
  { field: 'referencesDetected', headerName: 'References Detected', flex: 1, sortable: true, type: 'number' },
  {
    field: 'status',
    headerName: 'Status',
    flex: 0.8,
    sortable: true,
    valueFormatter: (params) => formatPracticeStatus(params?.value !== undefined ? params.value : params),
  },
]

/**
 * HomePage layout:
 * - Left column (40% width) split vertically:
 *   - Top Left (20%)
 *   - Bottom Left (20%)
 * - Right column (60% width) for upload area.
 */
const HomePage = () => {
  const navigate = useNavigate()
  const [isUploading, setIsUploading] = React.useState(false)
  const [uploadError, setUploadError] = React.useState(null)

  const handleFileSelected = () => {
    setUploadError(null)
  }

  const handleAnalyze = async (file) => {
    if (!file) {
      return
    }

    setIsUploading(true)
    setUploadError(null)

    try {
      const { practice_id: practiceId } = await uploadPractice(file)
      if (!practiceId) {
        throw new Error('No practice ID returned from server')
      }
      navigate(`/sessions/${practiceId}`)
    } catch (error) {
      console.error('Error uploading file:', error)
      setUploadError(error.message || 'Failed to upload and analyze file')
    } finally {
      setIsUploading(false)
    }
  }

  const {
    data: practicesData,
    isLoading: isPracticesLoading,
    isError: isPracticesError,
    error: practicesError,
  } = usePractices()
  const practices = React.useMemo(() => practicesData?.items ?? [], [practicesData])
  const practicesTotal = practicesData?.total ?? practices.length

  const {
    data: referencesData,
    isLoading: isReferencesLoading,
    isError: isReferencesError,
    error: referencesError,
  } = useReferences()
  const references = React.useMemo(() => referencesData?.items ?? [], [referencesData])
  const referencesTotal = referencesData?.total ?? references.length

  const handlePreviousPracticeClick = (row) => {
    if (row?.id !== undefined && row?.id !== null) {
      navigate(`/sessions/${row.id}`)
    }
  }

  const goToReferenceLibrary = () => navigate('/reference-library')
  const goToPracticeLibrary = () => navigate('/practice-library')

  const handleReferenceClick = (row) => {
    if (row?.id) {
      // Extract numeric ID from 'ref-{id}' format
      const referenceId = row.id.replace('ref-', '')
      navigate(`/reference/${referenceId}`)
    }
  }

  const accuracyTrend = React.useMemo(() => {
    return practices
      .filter((practice) => practice.accuracyPercent != null && practice.performedAt)
      .map((practice) => ({ date: practice.performedAt, alignment_score: practice.accuracyPercent }))
      .sort((a, b) => new Date(a.date) - new Date(b.date))
      .slice(-15)
  }, [practices])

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
                <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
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
                  {!isReferencesLoading && !isReferencesError && (
                    <Typography variant="body2" color="text.secondary">
                      {referencesTotal} {referencesTotal === 1 ? 'reference' : 'references'}
                    </Typography>
                  )}
                </Box>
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
                {!isReferencesLoading && !isReferencesError && references.length === 0 && (
                  <Typography variant="body2" color="text.secondary">
                    No references yet — visit the Reference Library to upload one.
                  </Typography>
                )}
                {!isReferencesLoading && !isReferencesError && references.length > 0 && (
                  <FileTable
                    data={references}
                    onRowClick={handleReferenceClick}
                    secondColumn={REFERENCE_SECOND_COLUMN}
                    extraColumns={REFERENCE_COLUMNS}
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
                <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
                  <Typography
                    variant="h6"
                    gutterBottom
                    sx={{ cursor: 'pointer', display: 'inline-flex', alignItems: 'center' }}
                    tabIndex={0}
                    role="link"
                    onClick={goToPracticeLibrary}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        goToPracticeLibrary()
                      }
                    }}
                  >
                    Previous Practices
                  </Typography>
                  {!isPracticesLoading && !isPracticesError && (
                    <Typography variant="body2" color="text.secondary">
                      {practicesTotal} {practicesTotal === 1 ? 'practice' : 'practices'}
                    </Typography>
                  )}
                </Box>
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
                {!isPracticesLoading && !isPracticesError && practices.length === 0 && (
                  <Typography variant="body2" color="text.secondary">
                    No practices yet — upload a recording to analyze your first practice.
                  </Typography>
                )}
                {!isPracticesLoading && !isPracticesError && practices.length > 0 && (
                  <FileTable
                    data={practices}
                    onRowClick={handlePreviousPracticeClick}
                    extraColumns={PRACTICE_COLUMNS}
                  />
                )}
              </Paper>
            </Grid>
          </Grid>
        </Grid>

        {/* Right column: 60% (using 7/12 ≈ 58.3%), split into upload area and progress dashboard */}
        <Grid item xs={12} md={7} sx={{ height: '100%' }}>
          <Grid
            container
            direction="column"
            spacing={2}
            sx={{ height: '100%' }}
          >
            <Grid item sx={{ flex: 3 }}>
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
                {uploadError && (
                  <Alert severity="error" sx={{ width: '100%', maxWidth: 600 }}>
                    {uploadError}
                  </Alert>
                )}
                {isUploading && (
                  <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
                    <CircularProgress />
                    <Typography variant="body2" color="text.secondary">
                      Uploading file...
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

            <Grid item sx={{ flex: 2 }}>
              <Paper
                elevation={3}
                sx={{
                  height: '100%',
                  p: 2,
                  display: 'flex',
                  flexDirection: 'column',
                }}
              >
                <Typography variant="h6" gutterBottom>
                  Progress Overview
                </Typography>
                {accuracyTrend.length === 0 ? (
                  <Typography variant="body2" color="text.secondary">
                    Analyze a few practices to see your accuracy trend here.
                  </Typography>
                ) : (
                  <HistoricalLineChart
                    data={accuracyTrend}
                    dataKey="alignment_score"
                    color="#2e7d32"
                    height={190}
                    yAxisLabel="Accuracy %"
                    lineName="Accuracy"
                    valueFormatter={(value) => `${value.toFixed(1)}%`}
                    yDomainMin={0}
                    yDomainMax={100}
                  />
                )}
              </Paper>
            </Grid>
          </Grid>
        </Grid>
      </Grid>
    </Box>
  )
}

export default HomePage


