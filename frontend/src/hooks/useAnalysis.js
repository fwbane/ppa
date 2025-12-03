import { useQuery } from '@tanstack/react-query'

/**
 * Fetches detailed analysis data for a session
 * @param {number|string} sessionId - The session ID to fetch analysis for
 * @returns {Object} Query result with analysis data
 */
export const useAnalysis = (sessionId) => {
  return useQuery({
    queryKey: ['analysis', sessionId],
    queryFn: async () => {
      if (!sessionId) {
        throw new Error('Session ID is required')
      }

      const response = await fetch(`/api/v1/sessions/${sessionId}`)

      if (!response.ok) {
        const contentType = response.headers.get('content-type') || ''
        if (!contentType.includes('application/json')) {
          throw new Error('Backend not returning JSON, using mock data')
        }
        throw new Error(`Failed to fetch analysis: ${response.statusText}`)
      }

      const data = await response.json()
      return data
    },
    enabled: !!sessionId,
  })
}

