import * as React from 'react'
import { Box } from '@mui/material'
import { getSpanColor } from './spanColors.js'

/**
 * GlobalMinimap: Canvas-based session timeline with span blocks and interactive window selection.
 * 
 * Interaction model:
 * - Click (no drag): recenter the current viewport on the clicked position
 * - Click and drag: select a new time window (from drag start to drag end)
 */
const GlobalMinimap = ({ durationSec, spans, timeWindow, onTimeWindowChange }) => {
  const canvasRef = React.useRef(null)
  const [isDragging, setIsDragging] = React.useState(false)
  const [dragStart, setDragStart] = React.useState(null)
  const [dragEnd, setDragEnd] = React.useState(null)
  const [hoveredSpan, setHoveredSpan] = React.useState(null)
  const [mousePos, setMousePos] = React.useState({ x: 0, y: 0 })

  const MIN_WINDOW_SEC = 5

  // Convert pixel X to time in seconds
  const pxToTime = React.useCallback(
    (px, canvasWidth) => {
      return (px / canvasWidth) * durationSec
    },
    [durationSec],
  )

  // Convert time to pixel X
  const timeToPx = React.useCallback(
    (time, canvasWidth) => {
      return (time / durationSec) * canvasWidth
    },
    [durationSec],
  )

  // Render the minimap
  React.useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return

    const ctx = canvas.getContext('2d')
    const rect = canvas.getBoundingClientRect()
    const dpr = window.devicePixelRatio || 1
    canvas.width = rect.width * dpr
    canvas.height = rect.height * dpr
    ctx.scale(dpr, dpr)

    const w = rect.width
    const h = rect.height

    // Clear
    ctx.clearRect(0, 0, w, h)

    // Background (unlabeled regions)
    ctx.fillStyle = '#E0E0E0'
    ctx.fillRect(0, 0, w, h)

    // Span blocks
    if (spans && spans.length > 0) {
      for (const span of spans) {
        const st = span.startTime ?? span.start_time ?? 0
        const et = span.endTime ?? span.end_time ?? st
        const refId = span.ref_id
        const x1 = timeToPx(st, w)
        const x2 = timeToPx(et, w)
        ctx.fillStyle = getSpanColor(refId)
        ctx.fillRect(x1, 0, x2 - x1, h)
      }
    }

    // Current viewport viewfinder (or drag selection)
    let vStart = timeWindow.start
    let vEnd = timeWindow.end

    if (isDragging && dragStart !== null && dragEnd !== null) {
      // Show drag selection preview
      vStart = Math.min(dragStart, dragEnd)
      vEnd = Math.max(dragStart, dragEnd)
    }

    const vx1 = timeToPx(vStart, w)
    const vx2 = timeToPx(vEnd, w)

    ctx.strokeStyle = '#1976d2'
    ctx.lineWidth = 3
    ctx.strokeRect(vx1, 0, vx2 - vx1, h)

    ctx.fillStyle = 'rgba(25, 118, 210, 0.15)'
    ctx.fillRect(vx1, 0, vx2 - vx1, h)
  }, [durationSec, spans, timeWindow, isDragging, dragStart, dragEnd, timeToPx])

  const handleMouseDown = React.useCallback(
    (e) => {
      const canvas = canvasRef.current
      if (!canvas) return
      const rect = canvas.getBoundingClientRect()
      const x = e.clientX - rect.left
      const clickTime = pxToTime(x, rect.width)

      setIsDragging(true)
      setDragStart(clickTime)
      setDragEnd(clickTime)
    },
    [pxToTime],
  )

  const handleMouseMove = React.useCallback(
    (e) => {
      const canvas = canvasRef.current
      if (!canvas) return
      const rect = canvas.getBoundingClientRect()
      const x = e.clientX - rect.left
      const moveTime = pxToTime(x, rect.width)

      // Update mouse position for tooltip
      setMousePos({ x: e.clientX, y: e.clientY })

      if (isDragging) {
        setDragEnd(moveTime)
      } else {
        // Check if hovering over a span
        const hoveredSpanMatch = spans?.find((span) => {
          const st = span.startTime ?? span.start_time ?? 0
          const et = span.endTime ?? span.end_time ?? st
          return moveTime >= st && moveTime <= et
        })
        setHoveredSpan(hoveredSpanMatch || null)
      }
    },
    [isDragging, pxToTime, spans],
  )

  const handleMouseUp = React.useCallback(() => {
    if (!isDragging) return
    setIsDragging(false)

    if (dragStart === null || dragEnd === null) return

    const delta = Math.abs(dragEnd - dragStart)

    if (delta < 0.5) {
      // Click without drag: recenter current window on clicked position
      const currentWidth = timeWindow.end - timeWindow.start
      const halfWidth = currentWidth / 2
      let newStart = dragStart - halfWidth
      let newEnd = dragStart + halfWidth

      // Clamp to [0, duration]
      if (newStart < 0) {
        newStart = 0
        newEnd = Math.min(durationSec, currentWidth)
      }
      if (newEnd > durationSec) {
        newEnd = durationSec
        newStart = Math.max(0, durationSec - currentWidth)
      }

      onTimeWindowChange?.(newStart, newEnd)
    } else {
      // Drag: select new window
      let s = Math.min(dragStart, dragEnd)
      let e = Math.max(dragStart, dragEnd)

      // Enforce minimum window
      if (e - s < MIN_WINDOW_SEC) {
        const mid = (s + e) / 2
        s = mid - MIN_WINDOW_SEC / 2
        e = mid + MIN_WINDOW_SEC / 2
      }

      // Clamp
      s = Math.max(0, s)
      e = Math.min(durationSec, e)

      onTimeWindowChange?.(s, e)
    }

    setDragStart(null)
    setDragEnd(null)
  }, [isDragging, dragStart, dragEnd, timeWindow, durationSec, onTimeWindowChange])

  React.useEffect(() => {
    if (isDragging) {
      window.addEventListener('mouseup', handleMouseUp)
      window.addEventListener('mousemove', handleMouseMove)
      return () => {
        window.removeEventListener('mouseup', handleMouseUp)
        window.removeEventListener('mousemove', handleMouseMove)
      }
    }
  }, [isDragging, handleMouseUp, handleMouseMove])

  const handleMouseLeave = React.useCallback(() => {
    setHoveredSpan(null)
  }, [])

  const formatTime = (seconds) => {
    const mins = Math.floor(seconds / 60)
    const secs = (seconds % 60).toFixed(1)
    return `${mins}:${secs.padStart(4, '0')}`
  }

  return (
    <Box sx={{ width: '100%', height: 60, position: 'relative', cursor: 'crosshair' }}>
      <canvas
        ref={canvasRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseLeave={handleMouseLeave}
        style={{ width: '100%', height: '100%', display: 'block' }}
      />
      {/* Tooltip */}
      {hoveredSpan && !isDragging && (
        <Box
          sx={{
            position: 'fixed',
            left: mousePos.x + 10,
            top: mousePos.y + 10,
            bgcolor: 'rgba(0, 0, 0, 0.85)',
            color: 'white',
            px: 1.5,
            py: 1,
            borderRadius: 1,
            fontSize: '0.75rem',
            pointerEvents: 'none',
            zIndex: 9999,
            whiteSpace: 'nowrap',
            boxShadow: 2,
          }}
        >
          <Box sx={{ fontWeight: 'bold', mb: 0.5 }}>
            {hoveredSpan.title || hoveredSpan.ref_title || `Reference ${hoveredSpan.ref_id}`}
          </Box>
          <Box>
            {formatTime(hoveredSpan.startTime ?? hoveredSpan.start_time ?? 0)} →{' '}
            {formatTime(hoveredSpan.endTime ?? hoveredSpan.end_time ?? 0)}
          </Box>
        </Box>
      )}
    </Box>
  )
}

export default GlobalMinimap

