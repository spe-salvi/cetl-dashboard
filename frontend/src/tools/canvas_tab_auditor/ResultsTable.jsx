import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'status',      label: 'Status',      width: 90 },
  { key: 'course_name', label: 'Course',      width: 220 },
  { key: 'course_code', label: 'Code',        width: 120 },
  { key: 'sis_id',      label: 'SIS ID',      width: 110 },
  { key: 'course_id',   label: 'Course ID',   width: 100 },
  { key: 'error',       label: 'Error',       width: 220 },
]

const PAGE_SIZE = 100

/** Coloured Yes/No/Error badge for a row's status. */
function StatusBadge({ value }) {
  if (value === 'Yes')   return <span className={`${styles.badge} ${styles.yes}`}>✓ Yes</span>
  if (value === 'No')    return <span className={`${styles.badge} ${styles.no}`}>✗ No</span>
  if (value === 'Error') return <span className={`${styles.badge} ${styles.errorBadge}`}>⚠ Error</span>
  return <span className={styles.dash}>—</span>
}

/** Renders one table cell: a badge for status, a dash for empty values, plain text otherwise. */
function Cell({ col, value }) {
  if (col.key === 'status') return <StatusBadge value={value} />
  if (value === null || value === undefined || value === '') {
    return <span className={styles.dash}>—</span>
  }
  const isMono = ['sis_id', 'course_code', 'course_id'].includes(col.key)
  return (
    <span className={isMono ? styles.mono : undefined} title={String(value)}>
      {String(value)}
    </span>
  )
}

/**
 * Table of per-course audit results with a text filter, a status filter, 100-row pages,
 * an Excel download link, and a New audit button.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (!q) return true
      return [r.course_name, r.course_code, r.sis_id, String(r.course_id)]
        .some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the status filter and jumps back to page 1. */
  function handleStatusChange(val) { setStatusFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course, code, SIS ID…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={statusFilter}
            onChange={e => handleStatusChange(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="Yes">Has tool</option>
            <option value="No">Missing tool</option>
            <option value="Error">Errors</option>
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} courses
          </span>
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>
              ↓ Download Excel
            </a>
          )}
          <button className={styles.newAudit} onClick={onReset}>
            New audit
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
                  No rows match the current filters.
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr
                key={`${row.course_id}-${i}`}
                className={`${styles.tr} ${
                  row.status === 'Yes' ? styles.trYes
                  : row.status === 'Error' ? styles.trError
                  : styles.trNo
                }`}
              >
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}>
                    <Cell col={col} value={row[col.key]} />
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
