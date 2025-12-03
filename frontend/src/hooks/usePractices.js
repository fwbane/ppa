import { useQuery } from '@tanstack/react-query'

// Mock fetch for /api/practices.
// In development, this simulates a backend and avoids JSON parse errors
// when the endpoint is not yet implemented.
const fetchPractices = async () => {
  // Try hitting the endpoint; if it fails or returns non-JSON, fall back to mock data.
  try {
    const response = await fetch('/api/practices')

    const contentType = response.headers.get('content-type') || ''

    if (!response.ok || !contentType.includes('application/json')) {
      throw new Error('Backend not returning JSON, using mock data')
    }

    const data = await response.json()
    return data
  } catch (err) {
    // Fallback mock data
    return [
      {
        id: 'sess-101',
        title: 'Morning practice - Bach Prelude',
        date: '2025-11-28',
        status: 'Analyzed',
      },
      {
        id: 'sess-102',
        title: 'Intonation focus - Mozart Concerto',
        date: '2025-11-29',
        status: 'In Progress',
      },
      {
        id: 'sess-103',
        title: 'Evening run-through - Chopin Etude',
        date: '2025-11-30',
        status: 'Analyzed',
      },
    ]
  }
}

export const usePractices = () => {
  return useQuery({
    queryKey: ['practices'],
    queryFn: fetchPractices,
  })
}

