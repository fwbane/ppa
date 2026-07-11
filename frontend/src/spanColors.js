/**
 * Deterministic color assignment for span blocks by ref_id.
 * Uses a fixed palette so the same reference always gets the same color.
 */

const SPAN_PALETTE = [
  '#4A90E2', // Blue
  '#7B68EE', // Medium slate blue
  '#50C878', // Emerald
  '#FF6B6B', // Coral red
  '#FFA500', // Orange
  '#9370DB', // Medium purple
  '#20B2AA', // Light sea green
  '#FF69B4', // Hot pink
  '#FFD700', // Gold
  '#87CEEB', // Sky blue
  '#98D8C8', // Mint
  '#F08080', // Light coral
]

/**
 * Get a consistent color for a reference ID.
 * @param {string | number} refId - The reference ID (new backend uses UUID strings)
 * @returns {string} Hex color string
 */
export function getSpanColor(refId) {
  if (refId == null) return '#CCCCCC'
  if (typeof refId === 'number') {
    return SPAN_PALETTE[refId % SPAN_PALETTE.length]
  }
  // String (UUID) id: hash to a stable index so the same reference always
  // gets the same color without assuming a numeric id.
  let hash = 0
  for (let i = 0; i < refId.length; i += 1) {
    hash = (hash * 31 + refId.charCodeAt(i)) | 0
  }
  return SPAN_PALETTE[Math.abs(hash) % SPAN_PALETTE.length]
}

