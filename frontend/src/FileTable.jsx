import * as React from 'react'
import { DataGrid } from '@mui/x-data-grid'

const DEFAULT_SECOND_COLUMN = { field: 'date', headerName: 'Date', flex: 1, sortable: true }

/**
 * Reusable table for displaying files.
 *
 * Props:
 * - data: Array<{ id: string | number, title: string, ... }>
 * - onRowClick: (row) => void
 * - secondColumn: MUI DataGrid column def rendered after Title (default: a 'date' column)
 * - extraColumns: additional MUI DataGrid column defs appended after that
 */
const FileTable = ({ data, onRowClick, secondColumn = DEFAULT_SECOND_COLUMN, extraColumns = [] }) => {
  const columns = React.useMemo(
    () => [
      { field: 'title', headerName: 'Title', flex: 2, sortable: true },
      secondColumn,
      ...extraColumns,
    ],
    [secondColumn, extraColumns],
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


