import { useQuery } from '@tanstack/react-query'
import { listReferences } from '../api/client'

/**
 * Transforms backend reference data to match FileTable format.
 * @param {Array} items - ReferenceSummary rows from GET /api/references
 * @returns {Array} Transformed references with id, title, date, status
 */
const transformReferences = (items) => {
  return items.map((ref) => {
    // Extract date from filename if it contains a date pattern (YYYY-MM-DD or YYYYMMDD).
    // The new backend, like the old one, doesn't send a reference date field directly.
    let date = null
    if (ref.filename) {
      const dateMatch = ref.filename.match(/(\d{4})-?(\d{2})-?(\d{2})/)
      if (dateMatch) {
        date = `${dateMatch[1]}-${dateMatch[2]}-${dateMatch[3]}`
      }
    }

    return {
      id: `ref-${ref.reference_id}`,
      title: ref.title || ref.filename || 'Untitled',
      date: date || 'N/A',
      status: 'Curated',
    }
  })
}

const fetchReferences = async () => {
  const { items } = await listReferences()
  return transformReferences(items)
}

export const useReferences = () => {
  return useQuery({
    queryKey: ['references'],
    queryFn: fetchReferences,
  })
}
