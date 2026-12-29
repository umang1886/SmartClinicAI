import type { ReactNode } from 'react'

export type TableColumn<Row> = {
  key: string
  header: string
  align?: 'left' | 'right'
  render: (row: Row) => ReactNode
}

type TableProps<Row> = {
  columns: Array<TableColumn<Row>>
  rows: Row[]
  getRowKey: (row: Row) => string
  caption?: string
}

export function Table<Row>({ caption, columns, getRowKey, rows }: TableProps<Row>) {
  return (
    <div className="table-scroll">
      <table className="data-table">
        {caption ? <caption className="visually-hidden">{caption}</caption> : null}
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                className={column.align === 'right' ? 'text-right' : undefined}
                key={column.key}
                scope="col"
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={getRowKey(row)}>
              {columns.map((column) => (
                <td
                  className={column.align === 'right' ? 'text-right' : undefined}
                  key={column.key}
                >
                  {column.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
