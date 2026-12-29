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
import MidiPlaybackControls from './MidiPlaybackControls.jsx'
import useMidiPlayback from './hooks/useMidiPlayback.js'
import PianoRollPlot from './PianoRollPlot.jsx'
import { getSegmentPerformance } from './api/client'
import { colorPerformanceNotes, VIZ_MODE_OPTIONS } from './colorModes.js'

const MS_PER_SECOND = 1000

const MAX_HISTOGRAM_BUCKETS = 40
const HISTOGRAM_OUTLIER_TAIL = 0.02 // clip 2% off each tail when sizing buckets

const percentile = (sortedValues, p) => {
  const idx = p * (sortedValues.length - 1)
  const lo = Math.floor(idx)
  const hi = Math.ceil(idx)
  if (lo === hi) return sortedValues[lo]
  return sortedValues[lo] + (sortedValues[hi] - sortedValues[lo]) * (idx - lo)
}

// Create histogram buckets from data. Sizing buckets off the raw min/max lets
// a handful of outliers stretch the bucket width until the bulk of the
// distribution collapses into one or two bars (or, with a fixed bucket size,
// explode the bucket count into hundreds that collapse to 0px wide in the
// flex layout). Instead, size buckets off the 2nd-98th percentile range and
// fold anything outside that window into the first/last bucket.
const createHistogram = (values, bucketSize) => {
  if (!values || values.length === 0) return []

  const sorted = [...values].sort((a, b) => a - b)
  const min = sorted[0]
  const max = sorted[sorted.length - 1]

  const rangeLow = percentile(sorted, HISTOGRAM_OUTLIER_TAIL)
  const rangeHigh = percentile(sorted, 1 - HISTOGRAM_OUTLIER_TAIL)
  const range = rangeHigh - rangeLow
  const effectiveBucketSize =
    range > 0 ? Math.max(bucketSize, range / MAX_HISTOGRAM_BUCKETS) : bucketSize
  bucketSize = effectiveBucketSize

  // Create bucket boundaries
  const bucketMin = Math.floor(rangeLow / bucketSize) * bucketSize
  const bucketMax = Math.ceil(rangeHigh / bucketSize) * bucketSize
  const numBuckets = Math.max(1, Math.round((bucketMax - bucketMin) / bucketSize))

  // Initialize buckets
  const buckets = []
  for (let i = 0; i < numBuckets; i++) {
    const start = bucketMin + i * bucketSize
    const end = start + bucketSize
    buckets.push({ start, end, count: 0 })
  }
  // Widen the edge buckets so their tooltip reflects the true extremes,
  // since outliers beyond the percentile window fold into them.
  buckets[0].start = Math.min(buckets[0].start, min)
  buckets[buckets.length - 1].end = Math.max(buckets[buckets.length - 1].end, max)

  // Fill buckets, clamping outliers on both ends into the edge buckets
  values.forEach((v) => {
    const bucketIdx = Math.max(0, Math.min(Math.floor((v - bucketMin) / bucketSize), numBuckets - 1))
    buckets[bucketIdx].count++
  })

  return buckets
}

const Histogram = ({ values, color = '#1976d2', label = '', unit = '', bucketSize = 1 }) => {
  if (!values || values.length === 0) {
    return (
      <Typography variant="caption" color="text.secondary">
        No data for {label}
      </Typography>
    )
  }

  const buckets = createHistogram(values, bucketSize)
  const maxCount = Math.max(...buckets.map((b) => b.count), 1)

  return (
    <Box sx={{ width: '100%', mt: 1 }}>
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.5 }}>
        Distribution of {label} (n={values.length})
      </Typography>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'flex-end',
          height: 120,
          bgcolor: '#fcfcfc',
          px: 1,
          pb: 1,
          borderRadius: 1,
          position: 'relative',
          border: '1px solid #efefef',
        }}
      >
        <Stack direction="row" spacing={0.3} alignItems="flex-end" sx={{ height: '100%', width: '100%' }}>
          {buckets.map((bucket, idx) => {
            const heightPct = (bucket.count / maxCount) * 100
            const displayStart = bucket.start.toFixed(1)
            const displayEnd = bucket.end.toFixed(1)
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
                    },
                  }}
                />
              </Tooltip>
            )
          })}
        </Stack>

        <Box sx={{ position: 'absolute', top: 4, right: 8, pointerEvents: 'none' }}>
          <Typography variant="caption" sx={{ fontSize: '0.65rem', color: 'text.secondary', display: 'block', textAlign: 'right' }}>
            Max: {maxCount} notes
          </Typography>
        </Box>
      </Box>
    </Box>
  )
}

const measured = (values) => values.filter((v) => v != null)

const describeHandGap = (gapMs, lagMs) => {
  if (gapMs == null) return 'N/A'
  const later = Math.abs(lagMs) < 3 ? 'neither hand leads' : `${lagMs > 0 ? 'right' : 'left'} hand usually ${Math.abs(lagMs).toFixed(0)} ms later`
  return `${gapMs.toFixed(0)} ms (${later})`
}

const formatMs = (val) => {
  if (val == null) return 'N/A'
  if (!Number.isFinite(Number(val))) return 'N/A'
  return `${Number(val).toFixed(1)} ms`
}

const formatScore = (val, decimals = 2) => {
  if (val == null) return 'N/A'
  if (!Number.isFinite(Number(val))) return 'N/A'
  return Number(val).toFixed(decimals)
}

// The new backend's MetricStatBundle uses { mean, median, stdev, min, max } --
// all already in the note's native unit (ms for timing/duration, no
// seconds->ms conversion needed like the old backend required).
const StatsTable = ({ stats, unit = '', label = '' }) => {
  if (!stats || stats.mean === undefined) {
    return (
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1, fontStyle: 'italic' }}>
        Stats for {label} not available.
      </Typography>
    )
  }
  const fmt = (v) => `${Number(v).toFixed(unit === 'ms' ? 1 : 3)}${unit ? ` ${unit}` : ''}`
  return (
    <Box sx={{ mt: 1, mb: 2 }}>
      <Stack direction="row" spacing={3} flexWrap="wrap" sx={{ bgcolor: '#fbfbfb', p: 1.5, borderRadius: 1, border: '1px solid #f0f0f0' }}>
        {[
          ['Mean', stats.mean],
          ['Median', stats.median],
          ['Std Dev', stats.stdev],
          ['Min', stats.min],
          ['Max', stats.max],
        ].map(([name, value]) => (
          <Box key={name}>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', textTransform: 'uppercase', fontSize: '0.65rem', fontWeight: 'bold' }}>
              {name}
            </Typography>
            <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
              {fmt(value)}
            </Typography>
          </Box>
        ))}
      </Stack>
    </Box>
  )
}

const PerformanceDetailPage = () => {
  const { practiceId, segmentId } = useParams()
  const navigate = useNavigate()

  const [performance, setPerformance] = React.useState(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [error, setError] = React.useState(null)
  const [vizType, setVizType] = React.useState('timing')
  const [plotXRange, setPlotXRange] = React.useState(null)

  React.useEffect(() => {
    if (!practiceId || !segmentId) {
      navigate('/')
      return
    }

    let cancelled = false
    setIsLoading(true)
    setError(null)

    const load = async () => {
      try {
        const performanceDetail = await getSegmentPerformance(practiceId, segmentId)
        if (cancelled) return
        setPerformance(performanceDetail)
      } catch (err) {
        if (!cancelled) {
          console.error('Error loading performance:', err)
          setError(err.message || 'Failed to load performance')
        }
      } finally {
        if (!cancelled) setIsLoading(false)
      }
    }

    load()
    return () => {
      cancelled = true
    }
  }, [practiceId, segmentId, navigate])

  // colorPerformanceNotes' banding thresholds are ms-based (see
  // colorModes.js), but PianoRollPlot's axis is labeled "Time (s)" and
  // the playback hook's currentTime are seconds -- convert once here rather
  // than mixing units across the plot/cursor-sync logic below.
  const toSeconds = React.useCallback(
    (note) => ({
      ...note,
      start_time: note.start_time / MS_PER_SECOND,
      end_time: note.end_time / MS_PER_SECOND,
      ref_start_time: note.ref_start_time != null ? note.ref_start_time / MS_PER_SECOND : null,
      ref_end_time: note.ref_end_time != null ? note.ref_end_time / MS_PER_SECOND : null,
    }),
    [],
  )

  const plotNotes = React.useMemo(() => {
    if (!performance) return { referenceNotes: [], performanceNotes: [] }
    const colored = colorPerformanceNotes({
      referenceNotes: performance.reference_notes,
      performanceNotes: performance.performance_notes,
      vizType,
    })
    return {
      referenceNotes: colored.referenceNotes.map(toSeconds),
      performanceNotes: colored.performanceNotes.map(toSeconds),
    }
  }, [performance, vizType, toSeconds])

  // Playback synthesizes the segment's performance notes (seconds, keyed on
  // `performance` only so changing the viz mode doesn't stop playback).
  const playbackNotes = React.useMemo(
    () => (performance?.performance_notes || []).map(toSeconds),
    [performance, toSeconds],
  )
  const { isPlaying, currentTime, play, pause, seek } = useMidiPlayback(playbackNotes)
  const playbackRange = React.useMemo(() => {
    if (playbackNotes.length === 0) return null
    let first = Infinity
    let last = -Infinity
    for (const n of playbackNotes) {
      first = Math.min(first, n.start_time)
      last = Math.max(last, n.end_time)
    }
    return [first, last]
  }, [playbackNotes])

  // Resume where the cursor is if it's inside the segment, else start at the
  // segment's first note.
  const handlePlay = React.useCallback(() => {
    if (!playbackRange) return
    const [first, last] = playbackRange
    play(currentTime >= first && currentTime < last ? currentTime : first)
  }, [play, currentTime, playbackRange])

  const handleStop = React.useCallback(() => {
    pause()
    if (playbackRange) seek(playbackRange[0])
  }, [pause, seek, playbackRange])

  React.useEffect(() => {
    setPlotXRange(null)
  }, [practiceId, segmentId, vizType])

  const defaultPlotXRange = React.useMemo(() => {
    const allNotes = [...plotNotes.referenceNotes, ...plotNotes.performanceNotes]
    if (allNotes.length === 0) return null

    const starts = allNotes.map((n) => Number(n.start_time ?? 0))
    const ends = allNotes.map((n) => Number(n.end_time ?? n.start_time ?? 0))
    const minStart = Math.min(...starts)
    const maxEnd = Math.max(...ends)
    const span = Math.max(maxEnd - minStart, 0.01)
    const margin = Math.max(span * 0.05, 0.25)
    return [minStart - margin, maxEnd + margin]
  }, [plotNotes])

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

  // Aligned performance notes (excludes "extra" notes with no ref_note_index),
  // used for the raw-value histograms -- summary stats come from
  // performance.aggregate_stats (server-computed), but the histogram bars
  // need the full raw distribution.
  const matchedNotes = React.useMemo(
    () => (performance?.performance_notes || []).filter((n) => n.ref_note_index != null),
    [performance],
  )
  const timingValues = React.useMemo(() => matchedNotes.map((n) => n.signed_timing_error), [matchedNotes])
  // null = not measured for that note; keep those out of the histograms.
  const dynamicsValues = React.useMemo(() => measured(matchedNotes.map((n) => n.velocity_deviation)), [matchedNotes])
  const evennessValues = React.useMemo(
    () => measured(matchedNotes.map((n) => n.tempo_ratio_delta)).map((v) => v * 100),
    [matchedNotes],
  )
  const velocityValues = React.useMemo(() => (performance?.performance_notes || []).map((n) => n.velocity), [performance])
  const durationValues = React.useMemo(() => matchedNotes.map((n) => n.duration_error), [matchedNotes])
  const clusterOffsets = React.useMemo(() => measured(matchedNotes.map((n) => n.chord_offset)), [matchedNotes])

  const stats = performance?.aggregate_stats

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
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${practiceId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  if (!performance) {
    return (
      <Box sx={{ p: 3 }}>
        <Alert severity="warning">Performance not found</Alert>
        <Button sx={{ mt: 2 }} onClick={() => navigate(`/sessions/${practiceId}`)}>
          Back to Session
        </Button>
      </Box>
    )
  }

  const performanceTitle = performance.reference_title?.trim() || `Reference ${performance.reference_id}`
  const practiceFilename = performance.practice_filename || 'Unknown'

  const renderAnalysisDetail = () => {
    if (!stats) {
      return (
        <Typography variant="body2" color="text.secondary">
          Analysis not available for this performance yet.
        </Typography>
      )
    }

    switch (vizType) {
      case 'pitch':
        return (
          <Stack spacing={1}>
            <Typography variant="body2">Wrong notes: {stats.wrong_pitch_count}</Typography>
            <Typography variant="body2">Missed notes: {stats.missed_count}</Typography>
            <Typography variant="body2">Additional notes: {stats.extra_count}</Typography>
            <Typography variant="body2">Ornament notes: {stats.ornament_note_count ?? 0}</Typography>
          </Stack>
        )
      case 'timing':
        return (
          <Box>
            <StatsTable stats={stats.timing_error_stats} unit="ms" label="Timing Error" />
            <Typography variant="body2">Pauses: {stats.pause_count ?? 0}</Typography>
            <Typography variant="body2">Tempo variation: {formatScore(stats.tempo_variation_percent, 1)}%</Typography>
            <Histogram values={timingValues} color="#1976d2" label="Timing Error" unit="ms" bucketSize={5} />
          </Box>
        )
      case 'dynamics':
        return (
          <Box>
            <StatsTable stats={stats.velocity_deviation_stats} label="Louder (+) or softer (−) than its line" />
            <Histogram values={dynamicsValues} color="#9c27b0" label="velocity deviation" bucketSize={2} />
          </Box>
        )
      case 'evenness':
        return (
          <Box>
            <StatsTable stats={stats.tempo_evenness_stats} label="Tempo Evenness" />
            <Histogram values={evennessValues} color="#4caf50" label="hurried (+) or dragged (−) steps" unit="%" bucketSize={2} />
          </Box>
        )
      case 'velocity':
        return (
          <Box>
            <StatsTable stats={stats.velocity_stats} label="Note Velocity" />
            <Histogram values={velocityValues} color="#ff9800" label="MIDI Velocity" bucketSize={5} />
          </Box>
        )
      case 'duration':
        return (
          <Box>
            <StatsTable stats={stats.duration_error_stats} unit="ms" label="Duration Error" />
            <Histogram values={durationValues} color="#f44336" label="Duration Error" unit="ms" bucketSize={5} />
          </Box>
        )
      case 'cluster':
        return (
          <Box>
            <StatsTable stats={stats.cluster_offset_stats} unit="ms" label="Cluster Onset Offset" />
            <Typography variant="body2">Gap between hands: {describeHandGap(stats.hand_gap_ms, stats.hand_lag_ms)}</Typography>
            <Histogram values={clusterOffsets} color="#3f51b5" label="Cluster Onset Offset" unit="ms" bucketSize={5} />
          </Box>
        )
      default:
        return null
    }
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      <Stack direction="row" alignItems="center" spacing={2}>
        <Button variant="outlined" onClick={() => navigate(`/sessions/${practiceId}`)}>
          Back to Session
        </Button>
        <Typography variant="h5">Performance: {performanceTitle}</Typography>
        <Typography variant="body2" color="text.secondary">
          Session: {practiceFilename}
        </Typography>
      </Stack>

      <Paper elevation={3} sx={{ p: 3 }}>
        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          justifyContent="space-between"
          alignItems={{ xs: 'flex-start', sm: 'center' }}
          spacing={2}
          sx={{ mb: 2 }}
        >
          <Typography variant="h6">Performance Visualization</Typography>
          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel>Visualization</InputLabel>
            <Select value={vizType} label="Visualization" onChange={(e) => setVizType(e.target.value)}>
              {VIZ_MODE_OPTIONS.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        </Stack>

        <Box sx={{ position: 'relative', width: '100%', height: 640 }}>
          <PianoRollPlot
            key={`pianoroll-${practiceId}-${segmentId}`}
            referenceNotes={plotNotes.referenceNotes}
            performanceNotes={plotNotes.performanceNotes}
            vizType={vizType}
            onXRangeChange={setPlotXRange}
          />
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
              <Typography variant="h6">{formatScore(stats?.accuracy_percent, 1)}%</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Execution (timing, touch, evenness)
              </Typography>
              <Typography variant="h6">{formatScore(stats?.execution_score_percent, 1)}%</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Coverage
              </Typography>
              <Typography variant="h6">{formatScore(stats?.coverage_percent, 1)}%</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Missed
              </Typography>
              <Typography variant="h6">{stats?.missed_count ?? 0}</Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 2, minWidth: 200, flex: '1 1 200px' }}>
              <Typography variant="subtitle2" color="text.secondary">
                Extra
              </Typography>
              <Typography variant="h6">{stats?.extra_count ?? 0}</Typography>
            </Paper>
          </Stack>

          <Box sx={{ mt: 2 }}>
            <Typography variant="h6" gutterBottom>
              Overall Details
            </Typography>
            <Stack spacing={0.5}>
              <Typography variant="body2">
                Execution score: {formatScore(stats?.execution_score_percent, 1)}%
              </Typography>
              <Typography variant="body2">Timing error: {formatMs(stats?.avg_timing_error_ms)}</Typography>
              <Typography variant="body2">Evenness: {formatScore(stats?.avg_tempo_evenness, 3)}</Typography>
              <Typography variant="body2">Speed: {formatScore(stats?.notes_per_second, 1)} nps</Typography>
              <Typography variant="body2">Alignment cost: {formatScore(stats?.alignment_cost, 4)}</Typography>
              <Typography variant="body2">Matched notes: {stats?.matched_count ?? 0}</Typography>
              <Typography variant="body2">Togetherness: {formatScore(stats?.avg_togetherness, 3)}</Typography>
              <Typography variant="body2">Gap between hands: {describeHandGap(stats?.hand_gap_ms, stats?.hand_lag_ms)}</Typography>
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

      <Paper elevation={3} sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Playback
        </Typography>
        <MidiPlaybackControls
          isPlaying={isPlaying}
          currentTime={currentTime}
          onPlay={handlePlay}
          onPause={pause}
          onStop={handleStop}
          disabled={!playbackRange}
          hint="Synthesized from the performance notes; the red cursor follows playback."
        />
      </Paper>
    </Box>
  )
}

export default PerformanceDetailPage
