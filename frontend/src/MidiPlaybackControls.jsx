import * as React from 'react'
import { Button, Stack, Typography } from '@mui/material'
import PlayArrowIcon from '@mui/icons-material/PlayArrow'
import PauseIcon from '@mui/icons-material/Pause'
import StopIcon from '@mui/icons-material/Stop'

const formatTime = (seconds) => {
  if (!Number.isFinite(seconds)) return '0:00.0'
  const sign = seconds < 0 ? '-' : ''
  const abs = Math.abs(seconds)
  const minutes = Math.floor(abs / 60)
  const rest = (abs - minutes * 60).toFixed(1).padStart(4, '0')
  return `${sign}${minutes}:${rest}`
}

/**
 * Play/pause/stop buttons and a time readout for useMidiPlayback.
 * `hint` is a short caption describing where Play starts from.
 */
const MidiPlaybackControls = ({ isPlaying, currentTime, onPlay, onPause, onStop, disabled = false, hint }) => (
  <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
    {isPlaying ? (
      <Button variant="contained" startIcon={<PauseIcon />} onClick={onPause}>
        Pause
      </Button>
    ) : (
      <Button variant="contained" startIcon={<PlayArrowIcon />} onClick={onPlay} disabled={disabled}>
        Play
      </Button>
    )}
    {onStop && (
      <Button variant="outlined" startIcon={<StopIcon />} onClick={onStop} disabled={disabled}>
        Stop
      </Button>
    )}
    <Typography variant="body2" sx={{ fontVariantNumeric: 'tabular-nums' }} aria-label="Playback position">
      {formatTime(currentTime)}
    </Typography>
    {hint && (
      <Typography variant="body2" color="text.secondary">
        {hint}
      </Typography>
    )}
  </Stack>
)

export default MidiPlaybackControls
