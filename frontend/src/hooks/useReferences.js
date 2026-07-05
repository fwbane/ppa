import { useQuery } from '@tanstack/react-query'

/**
 * Transforms backend reference data to match FileTable format
 * @param {Array} references - Raw reference data from backend
 * @returns {Array} Transformed references with id, title, date, status
 */
const transformReferences = (references) => {
  return references.map((ref) => {
    // Extract date from filename if it contains a date pattern (YYYY-MM-DD or YYYYMMDD)
    let date = null
    if (ref.filename) {
      const dateMatch = ref.filename.match(/(\d{4})-?(\d{2})-?(\d{2})/)
      if (dateMatch) {
        // Format as YYYY-MM-DD
        date = `${dateMatch[1]}-${dateMatch[2]}-${dateMatch[3]}`
      }
    }

    return {
      id: `ref-${ref.id}`,
      title: ref.title || ref.filename || 'Untitled',
      date: date || 'N/A',
      status: 'Curated',
    }
  })
}

const fetchReferences = async () => {
  const response = await fetch('/api/v1/references')

  if (!response.ok) {
    throw new Error(`Failed to fetch references: ${response.statusText}`)
  }

  const data = await response.json()
  return transformReferences(data)
}

export const useReferences = () => {
  return useQuery({
    queryKey: ['references'],
    queryFn: fetchReferences,
  })
}

