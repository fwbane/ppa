import { useQuery } from '@tanstack/react-query'
import { listPractices } from '../api/client'
import { listRefetchInterval } from '../practiceStatus.js'

/**
 * Transforms backend practice data to match FileTable format.
 * @param {Array} items - PracticeSummary rows from GET /api/practices
 * @returns {Array} Transformed practices with id, title, date, referencesDetected,
 *   plus raw performedAt/accuracyPercent for the home page progress dashboard
 *   and the analysis status.
 */
const transformPractices = (items) => {
  return items.map((practice) => ({
    id: practice.practice_id,
    title: practice.filename || 'Untitled practice',
    date: practice.performed_at ? practice.performed_at.slice(0, 10) : 'N/A',
    referencesDetected: practice.detected_references_count ?? 0,
    performedAt: practice.performed_at ?? null,
    accuracyPercent: practice.accuracy_percent ?? null,
    status: practice.status ?? 'ready',
  }))
}

const fetchPractices = async () => {
  // 200 is the backend's max page size (see practices.py) -- large enough
  // to cover practice history for now without wiring up real pagination.
  const { items, total } = await listPractices({ limit: 200 })
  return { items: transformPractices(items), total }
}

export const usePractices = () => {
  return useQuery({
    queryKey: ['practices'],
    queryFn: fetchPractices,
    // Keep the table's status column live while an upload is being analyzed.
    refetchInterval: (query) => listRefetchInterval(query.state.data?.items),
  })
}
