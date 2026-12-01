/** Filterable, paginated table of batch result rows with the xlsx download link. */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'professor_query', label: 'Professor', width: 180 },
  { key: 'department_query', label: 'Department', width: 160 },
  { key: 'status', label: 'Status', width: 100 },
  { key: 'resolved_user', label: 'Resolved User', width: 180 },
  { key: 'resolved_department', label: 'Resolved Dept', width: 180 },
  { key: 'course_code', label: 'Course Code', width: 130 },
  { key: 'course_id', label: 'Course ID', width: 90 },
  { key: 'error', label: 'Detail', width: 220 },
]

const PAGE_SIZE = 100

const STATUS_LABELS = {
  success: 'Success', failed: 'Failed', needs_review: 'Needs review',
}

/** Coloured pill for a row's status. */
function StatusBadge({ status }) {
  const cls = { success: styles.yes, needs_review: styles.no, failed: styles.errorBadge }[status] || ''
  return <span className={`${styles.badge} ${cls}`}>{STATUS_LABELS[status] || status}</span>
}

/** One table cell: a status badge, a dash for empty values, or the value with a hover title. */
function Cell({ col, value }) {
  if (col.key === 'status') return <StatusBadge status={value} />
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  const isMono = ['course_code'].includes(col.key)
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/** Results table with text search, status filter and 100-row pages. */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (!q) return true
      return [r.professor_query, r.department_query, r.resolved_user, r.resolved_department, r.error]
        .some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Update the text filter and go back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Update the status filter and go back to page 1. */
  function handleStatusChange(val) { setStatusFilter(val); setPage(0) }

  const statusesPresent = useMemo(() => new Set(rows.map(r => r.status)), [rows])

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by professor, department, detail…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select className={styles.select} value={statusFilter} onChange={e => handleStatusChange(e.target.value)}>
            <option value="all">All statuses</option>
            {['success', 'needs_review', 'failed']
              .filter(s => statusesPresent.has(s))
              .map(s => <option key={s} value={s}>{STATUS_LABELS[s]}</option>)}
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>{filtered.length.toLocaleString()} of {rows.length.toLocaleString()} rows</span>
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>↓ Results xlsx</a>
          )}
          <button className={styles.newAudit} onClick={onReset}>New run</button>
        </div>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              {COLUMNS.map(col => (
                <th key={col.key} className={styles.th} style={{ minWidth: col.width }}>{col.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={COLUMNS.length} className={styles.empty}>
                  {rows.length === 0 ? 'No rows were processed.' : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.professor_query}-${i}`} className={styles.tr}>
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}><Cell col={col} value={row[col.key]} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className={styles.pagination}>
          <button className={styles.pageBtn} onClick={() => setPage(p => Math.max(0, p - 1))} disabled={page === 0}>←</button>
          <span className={styles.pageInfo}>Page {page + 1} of {totalPages}</span>
          <button className={styles.pageBtn} onClick={() => setPage(p => Math.min(totalPages - 1, p + 1))} disabled={page === totalPages - 1}>→</button>
        </div>
      )}
    </div>
  )
}
