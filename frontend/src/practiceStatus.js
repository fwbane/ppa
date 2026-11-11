// Practice analysis lifecycle, mirrored from the backend's
// practice_sessions.status: uploads return immediately with 'processing'
// and a background task moves the practice to 'ready' or 'failed'.

export const PRACTICE_POLL_INTERVAL_MS = 2000

const STATUS_LABELS = {
  processing: 'Processing…',
  ready: 'Ready',
  failed: 'Failed',
}

export const isProcessing = (practice) => practice?.status === 'processing'

export const formatPracticeStatus = (status) => STATUS_LABELS[status] ?? (status || 'Ready')

// react-query refetchInterval for practice lists: poll only while some row
// is still being analyzed.
export const listRefetchInterval = (items) =>
  Array.isArray(items) && items.some(isProcessing) ? PRACTICE_POLL_INTERVAL_MS : false

/**
 * Re-fetch a practice (or just its status) every `intervalMs` until its status is no longer
 * 'processing'. Each result goes to `onUpdate`; fetch errors go to `onError`
 * and polling continues. Returns a cancel function.
 */
export function pollWhileProcessing(fetchStatus, onUpdate, { intervalMs = PRACTICE_POLL_INTERVAL_MS, onError } = {}) {
  let cancelled = false
  let timer = null

  const schedule = () => {
    if (!cancelled) timer = setTimeout(tick, intervalMs)
  }

  const tick = async () => {
    let detail
    try {
      detail = await fetchStatus()
    } catch (err) {
      if (cancelled) return
      onError?.(err)
      schedule()
      return
    }
    if (cancelled) return
    onUpdate(detail)
    if (isProcessing(detail)) schedule()
  }

  schedule()
  return () => {
    cancelled = true
    clearTimeout(timer)
  }
}
