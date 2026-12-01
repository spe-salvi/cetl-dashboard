/** Filterable, paginated table of MS LTI scan results with an Excel download link. */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'course_id', label: 'Course (SIS ID)', width: 200 },
  { key: 'type_name', label: 'Detected Type',   width: 180 },
]

const PAGE_SIZE = 100

/** One table cell; empty values show a dash. */
function Cell({ value }) {
  if (!value) return <span className={styles.dash}>—</span>
  return <span title={String(value)}>{value}</span>
}

/**
 * Shows one row per (course, detected type), filterable by course text and
 * by type, 100 rows per page.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('all')
  const [page, setPage] = useState(0)

  const types = useMemo(() => [...new Set(rows.map(r => r.type_name))].sort(), [rows])

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (typeFilter !== 'all' && r.type_name !== typeFilter) return false
      if (!q) return true
      return r.course_id?.toString().toLowerCase().includes(q)
    })
  }, [rows, filter, typeFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Update the course text filter and go back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Update the type filter and go back to page 1. */
  function handleTypeChange(val) { setTypeFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={typeFilter}
            onChange={e => handleTypeChange(e.target.value)}
          >
            <option value="all">All detected types</option>
            {types.map(t => <option key={t} value={t}>{t}</option>)}
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} matches
          </span>
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>
              ↓ Download Excel
            </a>
          )}
          <button className={styles.newAudit} onClick={onReset}>
            New scan
          </button>
        </div>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              {COLUMNS.map(col => (
                <th key={col.key} className={styles.th} style={{ minWidth: col.width }}>
                  {col.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={COLUMNS.length} className={styles.empty}>
                  {rows.length === 0
                    ? 'No Microsoft OneNote/Office 365 usage was found.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.course_id}-${row.type_name}-${i}`} className={styles.tr}>
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}>
                    <Cell value={row[col.key]} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className={styles.pagination}>
          <button
            className={styles.pageBtn}
            onClick={() => setPage(p => Math.max(0, p - 1))}
            disabled={page === 0}
          >←</button>
          <span className={styles.pageInfo}>Page {page + 1} of {totalPages}</span>
          <button
            className={styles.pageBtn}
            onClick={() => setPage(p => Math.min(totalPages - 1, p + 1))}
            disabled={page === totalPages - 1}
          >→</button>
        </div>
      )}
    </div>
  )
}
