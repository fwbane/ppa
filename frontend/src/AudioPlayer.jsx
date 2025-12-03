import * as React from 'react'

/**
 * AudioPlayer component that embeds the native HTML <audio> element
 * and reports current playback time to parent every 100ms.
 *
 * Props:
 * - src: string - URL of the audio file
 * - onTimeUpdate: (currentTime: number) => void - Callback called every 100ms with current time
 * - controls?: boolean - Show native audio controls (default: true)
 * - autoPlay?: boolean - Auto-play the audio (default: false)
 * - ...other standard audio element props
 */
const AudioPlayer = ({
  src,
  onTimeUpdate,
  controls = true,
  autoPlay = false,
  ...otherProps
}) => {
  const audioRef = React.useRef(null)
  const lastUpdateRef = React.useRef(0)

  React.useEffect(() => {
    const audio = audioRef.current
    if (!audio || !onTimeUpdate) return

    const handleTimeUpdate = () => {
      const currentTime = audio.currentTime
      const now = Date.now()

      // Throttle updates to every 100ms
      if (now - lastUpdateRef.current >= 100) {
        onTimeUpdate(currentTime)
        lastUpdateRef.current = now
      }
    }

    audio.addEventListener('timeupdate', handleTimeUpdate)

    return () => {
      audio.removeEventListener('timeupdate', handleTimeUpdate)
    }
  }, [onTimeUpdate])

  return (
    <audio
      ref={audioRef}
      src={src}
      controls={controls}
      autoPlay={autoPlay}
      {...otherProps}
    />
  )
}

export default AudioPlayer

