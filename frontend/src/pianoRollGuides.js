export const buildPitchGuideShapes = ({ range, xref, yref }) => {
  const shapes = []
  const startPitch = Math.max(0, Math.floor(range.yMin))
  const endPitch = Math.min(127, Math.ceil(range.yMax))
  if (endPitch < startPitch) return shapes

  // Alternating octave bands for clear pitch grouping with low visual noise.
  const firstOctaveStart = Math.floor(startPitch / 12) * 12
  for (let octaveStart = firstOctaveStart; octaveStart <= endPitch; octaveStart += 12) {
    const octaveEnd = Math.min(octaveStart + 12, endPitch + 1)
    const octaveIndex = Math.floor(octaveStart / 12)
    const fill = octaveIndex % 2 === 0 ? '#faf7ee' : '#f4f1e8'
    shapes.push({
      type: 'rect',
      xref,
      yref,
      x0: range.xMin,
      x1: range.xMax,
      y0: Math.max(octaveStart, startPitch),
      y1: octaveEnd,
      fillcolor: fill,
      line: { width: 0 },
      layer: 'below',
    })
  }

  // Light semitone lines with stronger C-lines for orientation.
  for (let p = startPitch; p <= endPitch; p += 1) {
    const isC = ((p % 12) + 12) % 12 === 0
    shapes.push({
      type: 'line',
      xref,
      yref,
      x0: range.xMin,
      x1: range.xMax,
      y0: p,
      y1: p,
      line: {
        color: isC ? 'rgba(80,80,80,0.35)' : 'rgba(120,120,120,0.14)',
        width: isC ? 1.0 : 0.6,
      },
      layer: 'below',
    })
  }

  return shapes
}
