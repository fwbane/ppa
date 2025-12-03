import * as React from 'react'
import { DataGrid } from '@mui/x-data-grid'

/**
 * Reusable table for displaying files.
 *
 * Props:
 * - data: Array<{ id: string | number, title: string, date: string, status: string }>
 * - onRowClick: (row) => void
 */
const FileTable = ({ data, onRowClick }) => {
  const columns = React.useMemo(
    () => [
      { field: 'title', headerName: 'Title', flex: 2, sortable: true },
      { field: 'date', headerName: 'Date', flex: 1, sortable: true },
      { field: 'status', headerName: 'Status', flex: 1, sortable: true },
    ],
    [],
  )

  return (
    <div style={{ width: '100%', height: 400 }}>
      <DataGrid
        rows={data}
        columns={columns}
        disableRowSelectionOnClick
        sortingOrder={['asc', 'desc']}
        onRowClick={(params) => {
          if (onRowClick) {
            onRowClick(params.row)
          }
        }}
      />
    </div>
  )
}

export default FileTable


