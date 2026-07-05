import * as React from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  Box,
  Paper,
  Typography,
  Button,
  Stack,
  Alert,
  CircularProgress,
  Select,
  MenuItem,
  FormControl,
  InputLabel,
  Tooltip,
} from '@mui/material'
import AudioPlayer from './AudioPlayer.jsx'
import PianoRollPlot from './PianoRollPlot.jsx'

// Create histogram buckets from data
const createHistogram = (values, bucketSize) => {
  if (!values || values.length === 0) return []
  
  const min = Math.min(...values)
  const max = Math.max(...values)
  
  // Create bucket boundaries
  const bucketMin = Math.floor(min / bucketSize) * bucketSize
  const bucketMax = Math.ceil(max / bucketSize) * bucketSize
  const numBuckets = Math.round((bucketMax - bucketMin) / bucketSize)
  
  // Initialize buckets
  const buckets = []
  for (let i = 0; i <= numBuckets; i++) {
    const start = bucketMin + i * bucketSize
    const end = start + bucketSize
    buckets.push({ start, end, count: 0 })
  }
  
  // Fill buckets
  values.forEach(v => {
    const bucketIdx = Math.min(
      Math.floor((v - bucketMin) / bucketSize),
      numBuckets
    )
    if (bucketIdx >= 0 && bucketIdx < buckets.length) {
      buckets[bucketIdx].count++
    }
  })
  
  return buckets
}

const Histogram = ({ values, color = '#1976d2', label = "", unit = "", bucketSize = 0.01 }) => {
  if (!values || values.length === 0) {
    return (
      <Typography variant="caption" color="text.secondary">
        No data for {label}
      </Typography>
    )
  }

  const buckets = createHistogram(values, bucketSize)
  const maxCount = Math.max(...buckets.map(b => b.count), 1)

  return (
    <Box sx={{ width: '100%', mt: 1 }}>
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.5 }}>
        Distribution of {label} (n={values.length})
      </Typography>
      <Box sx={{ 
        display: 'flex', 
        alignItems: 'flex-end', 
        height: 120, 
        bgcolor: '#fcfcfc', 
        px: 1,
        pb: 1,
        borderRadius: 1, 
        position: 'relative',
        border: '1px solid #efefef',
      }}>
        <Stack direction="row" spacing={0.3} alignItems="flex-end" sx={{ height: '100%', width: '100%' }}>
          {buckets.map((bucket, idx) => {
            const heightPct = (bucket.count / maxCount) * 100
            const displayStart = unit === 'ms' ? (bucket.start * 1000).toFixed(0) : bucket.start.toFixed(2)
            const displayEnd = unit === 'ms' ? (bucket.end * 1000).toFixed(0) : bucket.end.toFixed(2)
            const tooltipText = `${displayStart} to ${displayEnd}${unit ? ` ${unit}` : ''}\nCount: ${bucket.count} notes`
            
            return (
              <Tooltip 
                key={idx} 
                title={<span style={{ whiteSpace: 'pre-line' }}>{tooltipText}</span>}
                arrow 
                placement="top"
                enterDelay={200}
                leaveDelay={0}
              >
                <Box 
                  sx={{ 
                    flex: 1, 
                    height: `${heightPct}%`,
                    minHeight: bucket.count > 0 ? '2px' : '0',
                    bgcolor: color,
                    opacity: 0.8,
                    borderRadius: '2px 2px 0 0',
                    cursor: 'pointer',
                    transition: 'opacity 0.2s',
                    '&:hover': {
                      opacity: 1,
                    }
                  }}
                />
              </Tooltip>
            )
          })}
        </Stack>

        {/* Max count label */}
        <Box sx={{ position: 'absolute', top: 4, right: 8, pointerEvents: 'none' }}>
          <Typography variant="caption" sx={{ fontSize: '0.65rem', color: 'text.secondary', display: 'block', textAlign: 'right' }}>
            Max: {maxCount} notes
          </Typography>
        </Box>
      </Box>
    </Box>
  )
}

const calculateDetailedStats = (values) => {
  if (!values || values.length === 0) return null
  const n = values.length
  const mean = values.reduce((a, b) => a + b, 0) / n
  const sorted = [...values].sort((a, b) => a - b)
  const median = n % 2 === 0 ? (sorted[n / 2 - 1] + sorted[n / 2]) / 2 : sorted[Math.floor(n / 2)]
  const std = Math.sqrt(values.reduce((sq, val) => sq + Math.pow(val - mean, 2), 0) / n)
  const min = Math.min(...values)
  const max = Math.max(...values)
  return { mean, median, std, min, max }
}

const formatMs = (val) => {
  if (!Number.isFinite(Number(val))) return 'N/A'
  return `${Number(val).toFixed(1)} ms`
}

const formatScore = (val, decimals = 2) => {
  if (!Number.isFinite(Number(val))) return 'N/A'
  return Number(val).toFixed(decimals)
}

const formatStat = (val, isMs = false) => {
  if (!Number.isFinite(Number(val))) return 'N/A'
  if (isMs) return `${(Number(val) * 1000).toFixed(1)} ms`
  return Number(val).toFixed(3)
}

const StatsTable = ({ stats, isMs = false, label = "" }) => {
  if (!stats || Object.keys(stats).length === 0 || stats.mean === undefined) {
    return (
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1, fontStyle: 'italic' }}>
        Stats for {label} not available.
      </Typography>
    )
  }
  return (
    <Box sx={{ mt: 1, mb: 2 }}>
       <Stack direction="row" spacing={3} flexWrap="wrap" sx={{ bgcolor: '#fbfbfb', p: 1.5, borderRadius: 1, border: '1px solid #f0f0f0' }}>
          <Box><Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>Mean</Typography><Typography variant="body2" sx={{ fontWeight: 'medium' }}>{formatStat(stats.mean, isMs)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>Median</Typography><Typography variant="body2" sx={{ fontWeight: 'medium' }}>{formatStat(stats.median, isMs)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>Std Dev</Typography><Typography variant="body2" sx={{ fontWeight: 'medium' }}>{formatStat(stats.std, isMs)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>Min</Typography><Typography variant="body2" sx={{ fontWeight: 'medium' }}>{formatStat(stats.min, isMs)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>Max</Typography><Typography variant="body2" sx={{ fontWeight: 'medium' }}>{formatStat(stats.max, isMs)}</Typography></Box>
       </Stack>
    </Box>
  )
}

const PerformanceDetailPage = () => {
  const { sessionId, performanceId } = useParams()
  const navigate = useNavigate()
  const numericSessionId = Number(sessionId)

  const [sessionData, setSessionData] = React.useState(null)
  const [performanceData, setPerformanceData] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [error, setError] = React.useState(null)
  const [vizType, setVizType] = React.useState('timing')
  const [vizData, setVizData] = React.useState(null)
  const [vizLoading, setVizLoading] = React.useState(false)
  const [vizError, setVizError] = React.useState(null)
  const [currentTime, setCurrentTime] = React.useState(0)
  const [audioUrl] = React.useState(null)
  const [plotXRange, setPlotXRange] = React.useState(null)

  // Link analysisMode to vizType
  const analysisMode = vizType

  // Fetch session and performance data
  React.useEffect(() => {
    const fetchPerformance = async () => {
      if (!sessionId || performanceId === undefined || Number.isNaN(numericSessionId)) {
        navigate('/')
        return
      }

      setIsLoading(true)
      setError(null)

      try {
        const response = await fetch(`/api/v1/sessions/${numericSessionId}`)

        if (!response.ok) {
          throw new Error(`Failed to fetch session: ${response.statusText}`)
        }

        const data = await response.json()
        setSessionData(data)

        // Get the specific performance/span
        const perfIndex = parseInt(performanceId)
        if (data.spans && Array.isArray(data.spans) && perfIndex < data.spans.length) {
          const span = data.spans[perfIndex]
          setPerformanceData(span)
        } else {
          throw new Error(`Performance ${performanceId} not found`)
        }
      } catch (err) {
        console.error('Error fetching performance:', err)
        setError(err.message || 'Failed to load performance')
      } finally {
        setIsLoading(false)
      }
    }

    fetchPerformance()
  }, [sessionId, performanceId, navigate, numericSessionId])

  // Fetch backend-driven visualization data when selection changes
  React.useEffect(() => {
    const perfIndex = Number(performanceId)
    if (Number.isNaN(numericSessionId) || Number.isNaN(perfIndex)) return

    setVizLoading(true)
    setVizError(null)

    const controller = new AbortController()

    const fetchVisualization = async () => {
      try {
        const response = await fetch(
          `/api/sessions/${numericSessionId}/performances/${perfIndex}/visualization?type=${vizType}`,
          { signal: controller.signal },
        )

        if (!response.ok) {
          throw new Error(`Failed to fetch visualization: ${response.statusText}`)
        }

        const data = await response.json()
        setVizData(data)
      } catch (err) {
        if (err.name === 'AbortError') return
        console.error('Error fetching visualization:', err)
        setVizError(err.message || 'Failed to load visualization')
      } finally {
        setVizLoading(false)
      }
    }

    fetchVisualization()

    return () => controller.abort()
  }, [numericSessionId, performanceId, vizType])

  const handleTimeUpdate = React.useCallback((time) => {
    setCurrentTime(time)
  }, [])

  React.useEffect(() => {
    setPlotXRange(null)
  }, [sessionId, performanceId, vizType])

  const defaultPlotXRange = React.useMemo(() => {
    const allNotes = [
      ...(vizData?.reference_notes || []),
      ...(vizData?.performance_notes || []),
    ]
    if (allNotes.length === 0) return null

    const starts = allNotes.map((n) => Number(n.start_time ?? 0))
    const ends = allNotes.map((n) => Number(n.end_time ?? n.start_time ?? 0))
    const minStart = Math.min(...starts)
    const maxEnd = Math.max(...ends)
    const span = Math.max(maxEnd - minStart, 0.01)
    const margin = Math.max(span * 0.05, 0.25)
    return [minStart - margin, maxEnd + margin]
  }, [vizData])

  React.useEffect(() => {
    if (!plotXRange && defaultPlotXRange) {
      setPlotXRange(defaultPlotXRange)
    }
  }, [plotXRange, defaultPlotXRange])

  const cursorLeftPercent = React.useMemo(() => {
    if (!plotXRange || !Number.isFinite(currentTime)) return null
    const [xMin, xMax] = plotXRange
    const span = xMax - xMin
    if (!Number.isFinite(span) || span <= 0) return null
    if (currentTime < xMin || currentTime > xMax) return null
    return ((currentTime - xMin) / span) * 100
  }, [currentTime, plotXRange])

  // Derived analysis data (must run every render to keep Hook order stable)
  const analysisResults = React.useMemo(
    () => performanceData?.analysis_results || {},
    [performanceData],
  )
  const notes = React.useMemo(() => analysisResults.notes || [], [analysisResults])
  const matchedNotes = React.useMemo(
    () => notes.filter((n) => n.match_type === 'matched'),
    [notes],
  )

  const performanceTitle = performanceData?.ref_title?.trim() || `Reference ${performanceData?.ref_id}`
  const sessionFilename = sessionData?.filename || 'Unknown'
  const timingOffsets = React.useMemo(
    () => matchedNotes.map((s) => s.signed_timing_error),
    [matchedNotes],
  )
  const dynamicsCurvature = React.useMemo(
    () => matchedNotes.map((s) => s.dynamic_jerkiness),
    [matchedNotes],
  )
  const clusterOffsets = React.useMemo(() => {
    const clusters = new Map()

    matchedNotes.forEach((note) => {
      const cid = Number(note.cluster_id)
      if (!Number.isFinite(cid) || cid < 0) return
      if (!clusters.has(cid)) clusters.set(cid, [])
      clusters.get(cid).push(note)
    })

    const diffs = []
    clusters.forEach((group) => {
      // Only consider real clusters (2+ notes)
      if (!group || group.length < 2) return
      const centroid =
        group.reduce((sum, n) => sum + Number(n.start_time || 0), 0) /
        group.length

      group.forEach((n) => {
        const start = Number(n.start_time)
        if (!Number.isFinite(start) || !Number.isFinite(centroid)) return
        diffs.push(start - centroid)
      })
    })

    return diffs
  }, [matchedNotes])
  const evennessOffsets = React.useMemo(
    () => matchedNotes.map((s) => s.tempo_evenness),
    [matchedNotes],
  )
  const velocityValues = React.useMemo(
    () => notes.map((s) => s.velocity),
    [notes],
  )
  const durationErrors = React.useMemo(
    () => matchedNotes.map((s) => s.duration_error),
    [matchedNotes],
  )

  // Use pre-calculated stats if available, otherwise compute from raw series
  const calculatedTimingStats = React.useMemo(() => calculateDetailedStats(timingOffsets), [timingOffsets])
  const timingStats = analysisResults.timing_stats?.mean !== undefined 
    ? analysisResults.timing_stats 
    : calculatedTimingStats
  
  const calculatedDynamicsStats = React.useMemo(() => calculateDetailedStats(dynamicsCurvature), [dynamicsCurvature])
  const dynamicsStats = analysisResults.dynamics_stats?.mean !== undefined 
    ? analysisResults.dynamics_stats 
    : calculatedDynamicsStats
  const clusterStats = React.useMemo(() => calculateDetailedStats(clusterOffsets), [clusterOffsets])
  
  const calculatedEvennessStats = React.useMemo(() => calculateDetailedStats(evennessOffsets), [evennessOffsets])
  const evennessStats = analysisResults.evenness_stats?.mean !== undefined 
    ? analysisResults.evenness_stats 
    : calculatedEvennessStats
  
  const calculatedVelocityStats = React.useMemo(() => calculateDetailedStats(velocityValues), [velocityValues])
  const velocityStats = analysisResults.velocity_stats?.mean !== undefined 
    ? analysisResults.velocity_stats 
    : calculatedVelocityStats
  
  const calculatedDurationStats = React.useMemo(() => calculateDetailedStats(durationErrors), [durationErrors])
  const durationStats = analysisResults.duration_stats?.mean !== undefined 
    ? analysisResults.duration_stats 
    : calculatedDurationStats

  if (isLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
        <CircularProgress />
        <Typography variant="body1" color="text.secondary" sx={{ ml: 2 }}>
          Loading performance...
        </Typography>
      </Box>
    )
  }

  if (error) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="error">{error}</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  if (!performanceData) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="warning">Performance not found</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  const renderAnalysisDetail = () => {
    if (!analysisResults || Object.keys(analysisResults).length === 0) {
      return (
        <Typography variant="body2" color="text.secondary">
          Analysis not available for this performance yet.
        </Typography>
      )
    }

    const numPerfNotes = performanceData.analysis_results?.notes?.length || 1

    switch (analysisMode) {
      case 'pitch':
        return (
          <Stack spacing={1}>
            <Typography variant="body2">Wrong notes: {analysisResults.num_wrong_notes || 0}</Typography>
            <Typography variant="body2">Missed notes: {analysisResults.num_missed_notes || 0}</Typography>
            <Typography variant="body2">Additional notes: {analysisResults.num_extra_notes || 0}</Typography>
          </Stack>
        )
      case 'timing':
        return (
          <Box>
            <StatsTable stats={timingStats} isMs={true} label="Timing Error" />
            <Histogram values={timingOffsets} color="#1976d2" label="Timing Error" unit="ms" bucketSize={0.005} />
          </Box>
        )
      case 'dynamics':
        return (
          <Box>
            <StatsTable stats={dynamicsStats} label="Dynamic Jerkiness" />
            <Histogram values={dynamicsCurvature} color="#9c27b0" label="Dynamic Jerkiness" bucketSize={0.5} />
          </Box>
        )
      case 'evenness':
        return (
          <Box>
            <StatsTable stats={evennessStats} label="Tempo Evenness" />
            <Histogram values={evennessOffsets} color="#4caf50" label="Tempo Evenness" bucketSize={0.02} />
          </Box>
        )
      case 'velocity':
        return (
          <Box>
            <StatsTable stats={velocityStats} label="Note Velocity" />
            <Histogram values={velocityValues} color="#ff9800" label="MIDI Velocity" bucketSize={5} />
          </Box>
        )
      case 'duration':
        return (
          <Box>
            <StatsTable stats={durationStats} isMs={true} label="Duration Error" />
            <Histogram values={durationErrors} color="#f44336" label="Duration Error" unit="ms" bucketSize={0.01} />
          </Box>
        )
      case 'cluster':
        return (
          <Box>
            <StatsTable stats={clusterStats} isMs={true} label="Cluster Onset Offset" />
            <Histogram values={clusterOffsets} color="#3f51b5" label="Cluster Onset Offset" unit="ms" bucketSize={0.005} />
          </Box>
        )
      default:
        return (
          <Stack spacing={1}>
            <Typography variant="body2">
              DTW Cost (normalized): {formatScore(analysisResults.dtw_cost / numPerfNotes)}
            </Typography>
            <Typography variant="body2">Right notes: {analysisResults.num_right_notes || 0}</Typography>
            <Typography variant="body2">Togetherness: {formatScore(analysisResults.togetherness_score, 4)}</Typography>
          </Stack>
        )
    }
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {/* Header */}
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate(`/sessions/${sessionId}`)}>
          Back to Session
        </Button>
        <Typography variant="h5">
          Performance: {performanceTitle}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Session: {sessionFilename}
        </Typography>
      </Stack>

      {/* Analysis Mode Selector + Metrics */}
      {/* Performance Piano Roll */}
      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          justifyContent="space-between"
          alignItems={{ xs: 'flex-start', sm: 'center' }}
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Typography variant="h6">
            Performance Visualization
          </Typography>
          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel>Visualization</InputLabel>
            <Select
              value={vizType}
              label="Visualization"
              onChange={(e) => setVizType(e.target.value)}
            >
              <MenuItem value="pitch">Pitch / Wrong Notes</MenuItem>
              <MenuItem value="timing">Timing Accuracy</MenuItem>
              <MenuItem value="dynamics">Dynamic evenness</MenuItem>
              <MenuItem value="evenness">Tempo evenness</MenuItem>
              <MenuItem value="velocity">Note velocity</MenuItem>
              <MenuItem value="cluster">Cluster tracking</MenuItem>
              <MenuItem value="duration">Duration</MenuItem>

            </Select>
          </FormControl>
        </Stack>

        {vizError && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {vizError}
          </Alert>
        )}

        <Box sx={{ position: 'relative', width: '100%', height: 640 }}>
          {vizLoading && (
            <Box
              sx={{
                position: 'absolute',
                top: 0,
                left: 0,
                right: 0,
                bottom: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                bgcolor: 'rgba(255,255,255,0.5)',
                zIndex: 10,
                borderRadius: 1,
              }}
            >
              <Stack direction="row" spacing={1} alignItems="center">
                <CircularProgress size={24} />
                <Typography variant="body2" color="text.secondary">
                  Updating visualization...
                </Typography>
              </Stack>
            </Box>
          )}

          {vizData ? (
            <PianoRollPlot
              key={`pianoroll-${sessionId}-${performanceId}`}
              referenceNotes={vizData.reference_notes || []}
              performanceNotes={vizData.performance_notes || []}
              vizType={vizType}
              onXRangeChange={setPlotXRange}
            />
          ) : (
            !vizLoading && (
              <Typography variant="body2" color="text.secondary">
                No visualization available yet.
              </Typography>
            )
          )}
          {cursorLeftPercent !== null && (
            <Box
              sx={{
                position: 'absolute',
                top: 0,
                bottom: 0,
                left: `${cursorLeftPercent}%`,
                width: '2px',
                bgcolor: '#ff4136',
                opacity: 0.85,
                pointerEvents: 'none',
                zIndex: 5,
              }}
            />
          )}
        </Box>
      </Paper>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack spacing={2}>
          <Stack direction="row" spacing={2} flexWrap="wrap">
            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Accuracy
              </Typography>
              <Typography variant="h6">{formatScore(analysisResults?.percent_right_notes, 1)}%</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Timing error
              </Typography>
              <Typography variant="h6">{formatMs(analysisResults?.average_onset_error * 1000)}</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Evenness
              </Typography>
              <Typography variant="h6">{formatScore(analysisResults?.avg_absolute_tempo_evenness, 3)}</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Speed
              </Typography>
              <Typography variant="h6">{formatScore(analysisResults?.notes_per_second, 1)} nps</Typography>
            </Paper>
          </Stack>

          <Box sx={{ mt: 2 }}>
            <Typography variant="h6" gutterBottom>
              Overall Details
            </Typography>
            <Stack spacing={0.5}>
              <Typography variant="body2">
                DTW Cost (normalized): {formatScore(analysisResults?.dtw_cost / (performanceData.analysis_results?.notes?.length || 1))}
              </Typography>
              <Typography variant="body2">
                Right notes: {analysisResults?.num_right_notes || 0}
              </Typography>
              <Typography variant="body2">
                Togetherness: {formatScore(analysisResults?.togetherness_score, 4)}
              </Typography>
            </Stack>
          </Box>

          <Box sx={{ mt: 2 }}>
            <Typography variant="h6" gutterBottom>
              {vizType.charAt(0).toUpperCase() + vizType.slice(1)} Details
            </Typography>
            {renderAnalysisDetail()}
          </Box>
        </Stack>
      </Paper>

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
    </Box>
  )
}

export default PerformanceDetailPage

