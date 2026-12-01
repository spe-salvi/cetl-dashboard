import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'name',            label: 'Course',         width: 220 },
  { key: 'sis_course_id',   label: 'SIS ID',          width: 150 },
  { key: 'previous_state',  label: 'Previous State',  width: 120 },
  { key: 'status',          label: 'Status',          width: 100 },
  { key: 'detail',          label: 'Detail',          width: 240 },
  { key: 'course_id',       label: 'Canvas ID',       width: 100 },
]

const PAGE_SIZE = 100

const STATUS_LABELS = {
  success: 'Success', skipped: 'Skipped', failed: 'Failed', dry_run: 'Would apply',
}

/** Colored label showing one course's outcome (Success, Skipped, Failed, Would apply). */
function StatusBadge({ status }) {
  const cls = {
    success: styles.yes, dry_run: styles.yes,
    skipped: styles.mono, failed: styles.no,
  }[status] || ''
  return <span className={`${styles.badge} ${cls}`}>{STATUS_LABELS[status] || status}</span>
}

/** Renders one table cell, with a dash for empty values and a badge for the status column. */
function Cell({ col, value }) {
  if (col.key === 'status') return <StatusBadge status={value} />
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  const isMono = col.key === 'sis_course_id' || col.key === 'course_id'
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/**
 * The results table: one row per course, with a search box, a status filter, 100-row pages,
 * and the Download Excel link.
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
      return [r.name, r.sis_course_id, r.detail].some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the search text and jumps back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the status filter and jumps back to page 1. */
  function handleStatusChange(val) { setStatusFilter(val); setPage(0) }

  const statusesPresent = useMemo(() => new Set(rows.map(r => r.status)), [rows])

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course, SIS ID, detail…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={statusFilter}
            onChange={e => handleStatusChange(e.target.value)}
          >
            <option value="all">All statuses</option>
            {['success', 'dry_run', 'skipped', 'failed']
              .filter(s => statusesPresent.has(s))
              .map(s => (
                <option key={s} value={s}>{STATUS_LABELS[s]}</option>
              ))}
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
            New run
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
                    ? 'No courses matched the term/modality filter.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.course_id}-${i}`} className={styles.tr}>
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
