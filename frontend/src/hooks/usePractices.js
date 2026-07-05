import { useQuery } from '@tanstack/react-query'

const fetchPractices = async () => {
  const response = await fetch('/api/sessions')

  if (!response.ok) {
    throw new Error(`Failed to fetch sessions: ${response.statusText}`)
  }

  const data = await response.json()
  return data
}

export const usePractices = () => {
  return useQuery({
    queryKey: ['practices'],
    queryFn: fetchPractices,
  })
}

