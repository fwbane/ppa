import { useQuery } from '@tanstack/react-query'
import { listPractices } from '../api/client'

/**
 * Transforms backend practice data to match FileTable format.
 * @param {Array} items - PracticeSummary rows from GET /api/practices
 * @returns {Array} Transformed practices with id, title, date, status
 */
const transformPractices = (items) => {
  return items.map((practice) => ({
    id: practice.practice_id,
    title: practice.filename || 'Untitled practice',
    date: practice.performed_at ? practice.performed_at.slice(0, 10) : 'N/A',
    status: practice.accuracy_percent != null ? 'Analyzed' : 'Processing',
  }))
}

const fetchPractices = async () => {
  const { items } = await listPractices()
  return transformPractices(items)
}

export const usePractices = () => {
  return useQuery({
    queryKey: ['practices'],
    queryFn: fetchPractices,
  })
}
