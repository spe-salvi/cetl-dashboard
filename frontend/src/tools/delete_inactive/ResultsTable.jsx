import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'course_name',    label: 'Course',       width: 200 },
  { key: 'sis_course_id',  label: 'SIS Course ID', width: 170 },
  { key: 'sis_user_id',    label: 'SIS User ID',   width: 110 },
  { key: 'sis_section_id', label: 'SIS Section',   width: 110 },
  { key: 'role',           label: 'Role',          width: 90 },
  { key: 'status',         label: 'Status',        width: 100 },
  { key: 'detail',         label: 'Detail',        width: 220 },
]

const PAGE_SIZE = 100

const STATUS_LABELS = {
  targeted: 'Would delete', deleted: 'Deleted', failed: 'Failed',
}

/** Coloured label for a row's outcome (Would delete / Deleted / Failed). */
function StatusBadge({ status }) {
  const cls = {
    deleted: styles.yes, targeted: styles.mono, failed: styles.no,
  }[status] || ''
  return <span className={`${styles.badge} ${cls}`}>{STATUS_LABELS[status] || status}</span>
}

/** Renders one table cell: a badge for status, a dash for blanks, monospace for SIS IDs. */
function Cell({ col, value }) {
  if (col.key === 'status') return <StatusBadge status={value} />
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  const isMono = ['sis_course_id', 'sis_user_id', 'sis_section_id'].includes(col.key)
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/**
 * Paged table of every targeted enrollment, with a text filter, a status
 * filter, the rollback CSV / audit xlsx links, and a New run button.
 */
export default function ResultsTable({ rows, rollbackUrl, downloadUrl, dryRun, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (!q) return true
      return [r.course_name, r.sis_course_id, r.sis_user_id, r.detail]
        .some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the status filter and jumps back to the first page. */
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
            {['targeted', 'deleted', 'failed']
              .filter(s => statusesPresent.has(s))
              .map(s => (
                <option key={s} value={s}>{STATUS_LABELS[s]}</option>
              ))}
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} enrollments
          </span>
          {rollbackUrl && (
            <a className={styles.download} href={rollbackUrl} download>
              ↓ Rollback CSV{dryRun ? ' (preview)' : ''}
            </a>
          )}
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>
              ↓ Audit xlsx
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
                    ? 'No inactive enrollments were targeted for this term.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.enrollment_id}-${i}`} className={styles.tr}>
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
