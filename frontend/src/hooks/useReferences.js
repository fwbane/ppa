import { useQuery } from '@tanstack/react-query'
import { listReferences } from '../api/client'

/**
 * Transforms backend reference data to match FileTable format.
 * @param {Array} items - ReferenceSummary rows from GET /api/references
 * @returns {Array} Transformed references with id, title, timesPlayed, mostRecentAccuracy
 */
const transformReferences = (items) => {
  return items.map((ref) => ({
    id: `ref-${ref.reference_id}`,
    title: ref.title || ref.filename || 'Untitled',
    timesPlayed: ref.times_performed ?? 0,
    mostRecentAccuracy: ref.latest_accuracy_percent ?? null,
  }))
}

const fetchReferences = async () => {
  // 200 is the backend's max page size (see references.py) -- large enough
  // to cover the whole library for now without wiring up real pagination.
  const { items, total } = await listReferences({ limit: 200 })
  return { items: transformReferences(items), total }
}

export const useReferences = () => {
  return useQuery({
    queryKey: ['references'],
    queryFn: fetchReferences,
  })
}
