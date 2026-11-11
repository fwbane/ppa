import '@testing-library/jest-dom'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
    {
      pitch: 60,
      onset: 950,
      duration: 500,
      velocity: 85,
      ref_note_index: 0,
      signed_timing_error: -50,
      tempo_evenness: 0.1,
      dynamic_jerkiness: null,
      duration_error: 12,
    },
  ],
  aggregate_stats: {
    accuracy_percent: 91.3,
    coverage_percent: 80,
    execution_score_percent: 73.44,
    missed_count: 3,
    extra_count: 2,
    matched_count: 17,
    wrong_pitch_count: 1,
    avg_timing_error_ms: 23.456,
    duration_error_stats: { mean: 12, median: 11, stdev: 4, min: -6, max: 31 },
  },
}

// The value rendered in a summary tile, found through the tile's caption.
const tileValue = (caption) => screen.getByText(caption).nextElementSibling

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
    expect(screen.getByText('Session: sample.mid')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Play/i })).toBeInTheDocument()

    // Summary tiles and the execution score come from aggregate_stats.
    expect(tileValue('Accuracy')).toHaveTextContent(/^91\.3%$/)
    expect(tileValue('Coverage')).toHaveTextContent(/^80\.0%$/)
    expect(tileValue('Missed')).toHaveTextContent(/^3$/)
    expect(tileValue('Extra')).toHaveTextContent(/^2$/)
    expect(screen.getByText('Execution score: 73.4%')).toBeInTheDocument()
    expect(screen.getByText('Timing error: 23.5 ms')).toBeInTheDocument()
    expect(screen.getByText('Matched notes: 17')).toBeInTheDocument()

    // The visualization selector starts on timing and offers a Duration mode.
    const selector = screen.getByRole('combobox')
    expect(screen.getAllByText('Visualization').length).toBeGreaterThan(0)
    expect(screen.getByText('Timing Details')).toBeInTheDocument()
    expect(screen.queryByText(/Duration/i)).not.toBeInTheDocument()

    fireEvent.mouseDown(selector)
    fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: /Duration/i }))

    expect(await screen.findByText('Duration Details')).toBeInTheDocument()
    expect(screen.getByText('31.0 ms')).toBeInTheDocument()
  })
})
