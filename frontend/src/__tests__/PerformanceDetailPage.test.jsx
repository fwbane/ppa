import '@testing-library/jest-dom'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, it, vi, afterEach, beforeEach, expect } from 'vitest'
import PerformanceDetailPage from '../PerformanceDetailPage.jsx'

const sessionPayload = {
  filename: 'sample.mid',
  spans: [
    {
      ref_id: 1,
      ref_title: 'Reference Piece',
      analysis_results: {
        notes: [],
        reference_notes: [],
      },
    },
  ],
}

const vizPayload = {
  visualization_type: 'timing',
  reference_notes: [
    { pitch: 60, start_time: 1, end_time: 1.5, velocity: 80, color: '#e0e0e0', opacity: 0.5, hover_text: 'ref' },
  ],
  performance_notes: [
    { pitch: 60, start_time: 0.95, end_time: 1.45, velocity: 85, color: '#ff0000', opacity: 1, hover_text: 'test' },
  ],
}

describe('PerformanceDetailPage', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('fetches visualization data and renders selector', async () => {
    fetch.mockImplementation((url) => {
      if (typeof url === 'string' && url.includes('/api/v1/sessions/1')) {
        return Promise.resolve({
          ok: true,
          json: async () => sessionPayload,
        })
      }
      if (typeof url === 'string' && url.includes('/api/sessions/1/performances/0/visualization')) {
        return Promise.resolve({
          ok: true,
          json: async () => vizPayload,
        })
      }
      return Promise.resolve({
        ok: false,
        statusText: 'not found',
        json: async () => ({}),
      })
    })

    render(
      <MemoryRouter initialEntries={['/sessions/1/performances/0']}>
        <Routes>
          <Route path="/sessions/:sessionId/performances/:performanceId" element={<PerformanceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(fetch).toHaveBeenCalled())

    await waitFor(() => {
      const visualizationCall = fetch.mock.calls.find(
        ([url]) => typeof url === 'string' && url.includes('/api/sessions/1/performances/0/visualization?type=timing'),
      )
      expect(visualizationCall).toBeTruthy()
    })

    expect(await screen.findByText(/Performance Visualization/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Visualization/i })).toBeInTheDocument()
    expect(screen.getByText(/Duration/i)).toBeInTheDocument()
  })
})

