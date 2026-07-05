import * as React from 'react'
import { useDropzone } from 'react-dropzone'
import { Box, Paper, Typography, Button, Stack } from '@mui/material'

/**
 * FileUploader component
 * Props:
 * - onFileSelected: (file: File) => void - Called when a file is selected
 * - onAnalyze: (file: File) => void - Called when Analyze button is clicked
 * - disabled: boolean - Whether the uploader is disabled
 */
const FileUploader = ({ onFileSelected, onAnalyze, disabled = false }) => {
  const [selectedFile, setSelectedFile] = React.useState(null)

  const onDrop = React.useCallback(
    (acceptedFiles) => {
      if (acceptedFiles && acceptedFiles.length > 0) {
        const file = acceptedFiles[0]
        setSelectedFile(file)
        if (onFileSelected) {
          onFileSelected(file)
        }
      }
    },
    [onFileSelected],
  )

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    multiple: false,
  })

  const handleAnalyze = () => {
    if (selectedFile && onAnalyze) {
      onAnalyze(selectedFile)
    }
  }

  return (
    <Paper
      variant="outlined"
      sx={{
        p: 3,
        width: '100%',
        maxWidth: 600,
      }}
    >
      <Box
        {...getRootProps()}
        sx={{
          border: '2px dashed',
          borderColor: isDragActive ? 'primary.main' : 'grey.400',
          borderRadius: 2,
          p: 4,
          textAlign: 'center',
          cursor: disabled ? 'not-allowed' : 'pointer',
          bgcolor: disabled ? 'action.disabledBackground' : (isDragActive ? 'action.hover' : 'background.paper'),
          opacity: disabled ? 0.6 : 1,
        }}
      >
        <input {...getInputProps()} />
        <Typography variant="h6" gutterBottom>
          Drag &amp; drop a file here, or click to select
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Supported formats: audio or MIDI files for practice analysis.
        </Typography>
      </Box>

      <Stack
        direction="row"
        alignItems="center"
        justifyContent="space-between"
        sx={{ mt: 2 }}
      >
        <Typography variant="body2" color="text.secondary">
          {selectedFile
            ? `Selected file: ${selectedFile.name}`
            : 'No file selected yet.'}
        </Typography>

        <Button
          variant="contained"
          color="primary"
          onClick={handleAnalyze}
          disabled={!selectedFile || disabled}
        >
          Analyze
        </Button>
      </Stack>
    </Paper>
  )
}

export default FileUploader


