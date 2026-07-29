/**
 * Deterministic color assignment for span blocks by reference id.
 *
 * 16 hand-tuned slots: 8 hue families (each validated for lightness band,
 * chroma floor, and CVD-safe separation from its neighbors), each with a
 * light/dark step. A reference's color is a pure function of its id (hash
 * mod 16), so it never depends on load order and stays the same across every
 * practice and page reload. Past 16 distinct references, hues repeat -- at
 * that point color is a recognition aid, not the sole identifier; the
 * title text (tooltip, segment table) is the ground truth.
 */

const PALETTE = [
  '#3b88e7', // blue light
  '#1769c5', // blue dark
  '#fd7845', // orange light
  '#d95821', // orange dark
  '#36bf89', // aqua light
  '#009f6b', // aqua dark
  '#ea9e00', // yellow light
  '#c87f00', // yellow dark
  '#f587b0', // magenta light
  '#d36891', // magenta dark
  '#21931e', // green light
  '#007400', // green dark
  '#675dcc', // violet light
  '#4d3eab', // violet dark
  '#f55a57', // red light
  '#d13739', // red dark
]

function hashToUint32(str) {
  let hash = 0
  for (let i = 0; i < str.length; i += 1) {
    hash = (hash * 31 + str.charCodeAt(i)) | 0
  }
  return hash >>> 0
}

/**
 * Get a consistent color for a reference ID.
 * @param {string | number} refId - The reference ID (new backend uses UUID strings)
 * @returns {string} Hex color string
 */
export function getSpanColor(refId) {
  if (refId == null) return '#CCCCCC'
  const index = typeof refId === 'number' ? refId : hashToUint32(String(refId))
  return PALETTE[index % PALETTE.length]
}

