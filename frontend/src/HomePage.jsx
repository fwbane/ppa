import * as React from 'react'
import { Box, Grid, Paper, Typography } from '@mui/material'
import { useNavigate } from 'react-router-dom'
import FileUploader from './FileUploader.jsx'
import FileTable from './FileTable.jsx'
import { usePractices } from './hooks/usePractices'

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

  const handleFileSelected = (file) => {
    setSelectedFile(file)
  }

  const handleAnalyze = (file) => {
    // Navigate to practice-anatomy page with file data in state
    navigate('/practice-anatomy', { state: { file } })
  }

  // Mock data for Reference Library (still static for now)
  const referenceLibraryData = React.useMemo(
    () => [
      {
        id: 'ref-1',
        title: 'Bach Cello Suite No.1 - Prelude',
        date: '2025-10-01',
        status: 'Curated',
      },
      {
        id: 'ref-2',
        title: 'Mozart Violin Concerto No.3 - 1st Movement',
        date: '2025-10-12',
        status: 'Curated',
      },
      {
        id: 'ref-3',
        title: 'Chopin Etude Op.10 No.3',
        date: '2025-11-05',
        status: 'Curated',
      },
    ],
    [],
  )

  const {
    data: practices = [],
    isLoading: isPracticesLoading,
    isError: isPracticesError,
    error: practicesError,
  } = usePractices()

  const handlePreviousPracticeClick = (row) => {
    if (row?.id) {
      navigate(`/practice/${row.id}`)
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
                <Typography variant="h6" gutterBottom>
                  Reference Library
                </Typography>
                <FileTable
                  data={referenceLibraryData}
                  onRowClick={(row) => {
                    // Future: navigate to reference detail if desired
                    console.log('Reference Library row clicked', row)
                  }}
                />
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
            <FileUploader
              onFileSelected={handleFileSelected}
              onAnalyze={handleAnalyze}
            />
          </Paper>
        </Grid>
      </Grid>
    </Box>
  )
}

export default HomePage


