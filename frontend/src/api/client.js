// Shared client for the new FastAPI backend (backend/app), proxied at /api
// (see vite.config.js). Every fetch call in the app should go through here
// instead of calling fetch() directly, so endpoint paths, error handling,
// and the new backend's field-name differences (see below) live in one
// place rather than being repeated/duplicated across components.

const API_BASE = '/api'

async function request(path, options = {}) {
  const isFormData = options.body instanceof FormData
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
      ...options.headers,
    },
  })

  if (!response.ok) {
    const errorBody = await response.json().catch(() => null)
    const message = errorBody?.message || errorBody?.detail || response.statusText
    throw new Error(message || `Request to ${path} failed with status ${response.status}`)
  }

  if (response.status === 204) {
    return null
  }
  return response.json()
}

// ---------------------------------------------------------------------------
// Note-shape adapters
//
// The new backend represents notes as { onset, duration, ... } rather than
// the old { start_time, end_time, ... }. Rather than touch every component
// that reads start_time/end_time, normalize once here: every note-bearing
// response gets both onset/duration (as returned) AND derived start_time/
// end_time fields, so existing and new code can each use whichever they
// prefer during the phased migration.
// ---------------------------------------------------------------------------

function withDerivedTimes(note) {
  if (note == null || typeof note.onset !== 'number') {
    return note
  }
  return { ...note, start_time: note.onset, end_time: note.onset + (note.duration ?? 0) }
}

function normalizeNoteList(notes) {
  return (notes || []).map(withDerivedTimes)
}

// ---------------------------------------------------------------------------
// References
// ---------------------------------------------------------------------------

export function listReferences({ limit = 25, offset = 0 } = {}) {
  return request(`/references?limit=${limit}&offset=${offset}`)
}

export function getReference(referenceId) {
  return request(`/references/${referenceId}`).then((detail) => ({
    ...detail,
    notes: normalizeNoteList(detail.notes),
  }))
}

export function updateReference(referenceId, { title, composer } = {}) {
  const body = {}
  if (title !== undefined) body.title = title
  if (composer !== undefined) body.composer = composer
  return request(`/references/${referenceId}`, { method: 'PUT', body: JSON.stringify(body) })
}

export function uploadReference(file, { title, composer } = {}) {
  const formData = new FormData()
  formData.append('file', file)
  if (title) formData.append('title', title)
  if (composer) formData.append('composer', composer)
  return request('/references/upload', { method: 'POST', body: formData })
}

export function uploadReferenceBatch(files) {
  const formData = new FormData()
  for (const file of files) {
    formData.append('files', file)
  }
  return request('/references/upload-batch', { method: 'POST', body: formData })
}

// ---------------------------------------------------------------------------
// Practices
// ---------------------------------------------------------------------------

export function listPractices({ limit = 25, offset = 0 } = {}) {
  return request(`/practices?limit=${limit}&offset=${offset}`)
}

export function uploadPractice(file) {
  const formData = new FormData()
  formData.append('file', file)
  // file.lastModified (browser-reported OS mtime) lets the backend infer the
  // actual practice date instead of defaulting to server upload time.
  if (file.lastModified) {
    formData.append('client_modified_at', String(file.lastModified))
  }
  return request('/practices/upload', { method: 'POST', body: formData })
}

export function getPractice(practiceId) {
  return request(`/practices/${practiceId}`).then((detail) => ({
    ...detail,
    notes: normalizeNoteList(detail.notes),
  }))
}

// Lightweight { id, status, error_message }; no notes, so safe to poll.
export function getPracticeStatus(practiceId) {
  return request(`/practices/${practiceId}/status`)
}

export function deletePractice(practiceId) {
  return request(`/practices/${practiceId}`, { method: 'DELETE' })
}

export function addSegment(practiceId, { referenceId, startTime, endTime }) {
  return request(`/practices/${practiceId}/segments`, {
    method: 'POST',
    body: JSON.stringify({ reference_id: referenceId, start_time: startTime, end_time: endTime }),
  })
}

// Update ONE segment (per your usual workflow of nudging one or a few
// segments) -- do not resend the whole segment list.
export function updateSegment(practiceId, segmentId, { referenceId, startTime, endTime }) {
  return request(`/practices/${practiceId}/segments/${segmentId}`, {
    method: 'PUT',
    body: JSON.stringify({ reference_id: referenceId, start_time: startTime, end_time: endTime }),
  })
}

export function deleteSegment(practiceId, segmentId) {
  return request(`/practices/${practiceId}/segments/${segmentId}`, { method: 'DELETE' })
}

// Single-take performance view (preferred -- keeps separate takes of the
// same reference separately viewable/scored).
export function getSegmentPerformance(practiceId, segmentId) {
  return request(`/practices/${practiceId}/segments/${segmentId}/performance`).then(normalizePerformanceDetail)
}

// Combined view pooling every segment that matches a reference within this
// practice. Prefer getSegmentPerformance for a single take.
export function getReferencePerformance(practiceId, referenceId) {
  return request(`/practices/${practiceId}/performances/${referenceId}`).then(normalizePerformanceDetail)
}

function normalizePerformanceDetail(detail) {
  return {
    ...detail,
    performance_notes: normalizeNoteList(detail.performance_notes),
    reference_notes: normalizeNoteList(detail.reference_notes),
  }
}

export function getSegmentNotesWindow(practiceId, segmentId, { startTime, endTime }) {
  return request(
    `/practices/${practiceId}/segments/${segmentId}/notes?start_time=${startTime}&end_time=${endTime}`,
  ).then((window) => ({ ...window, items: normalizeNoteList(window.items) }))
}
