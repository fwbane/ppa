import '@testing-library/jest-dom'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, it, vi, afterEach, beforeEach, expect } from 'vitest'
import PerformanceDetailPage from '../PerformanceDetailPage.jsx'

vi.mock('react-plotly.js', () => ({
  default: () => null,
}))

const practicePayload = {
  id: 1,
  filename: 'sample.mid',
  notes: [],
}

const referencePayload = {
  id: 7,
  title: 'Reference Piece',
  notes: [],
}

// Times are milliseconds, as returned by the backend.
const performancePayload = {
  reference_id: 7,
  reference_notes: [
    { pitch: 60, onset: 1000, duration: 500, velocity: 80 },
  ],
  performance_notes: [
    { pitch: 60, onset: 950, duration: 500, velocity: 85, timing_error: -50 },
  ],
  aggregate_stats: null,
}

describe('PerformanceDetailPage', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('fetches practice, performance and reference and renders the page', async () => {
    const ok = (body) => Promise.resolve({ ok: true, status: 200, json: async () => body })
    fetch.mockImplementation((url) => {
      if (url === '/api/practices/1') return ok(practicePayload)
      if (url === '/api/practices/1/segments/2/performance') return ok(performancePayload)
      if (url === '/api/references/7') return ok(referencePayload)
      return Promise.resolve({ ok: false, status: 404, statusText: 'not found', json: async () => ({}) })
    })

    render(
      <MemoryRouter initialEntries={['/sessions/1/performances/2']}>
        <Routes>
          <Route path="/sessions/:practiceId/performances/:segmentId" element={<PerformanceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(fetch).toHaveBeenCalled())

    await waitFor(() => {
      const urls = fetch.mock.calls.map(([url]) => url)
      expect(urls).toContain('/api/practices/1')
      expect(urls).toContain('/api/practices/1/segments/2/performance')
      expect(urls).toContain('/api/references/7')
    })

    expect(await screen.findByText(/Performance Visualization/i)).toBeInTheDocument()
    expect(screen.getByText(/Performance: Reference Piece/i)).toBeInTheDocument()
    expect(screen.getByRole('combobox')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Play/i })).toBeInTheDocument()
  })
})
