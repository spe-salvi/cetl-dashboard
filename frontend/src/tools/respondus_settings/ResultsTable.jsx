import InstanceBanner from '../../shared/components/InstanceBanner.jsx'
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'any_present',       label: 'Any Present', width: 90 },
  { key: 'course_name',       label: 'Course',      width: 220 },
  { key: 'sis_course_id',     label: 'SIS ID',      width: 110 },
  { key: 'tab_enabled',       label: 'Tab',         width: 70 },
  { key: 'has_page',          label: 'Page',        width: 70 },
  { key: 'has_file',          label: 'File',        width: 70 },
  { key: 'has_link',          label: 'Link',        width: 70 },
  { key: 'has_classic_quiz',  label: 'Classic Quiz',width: 100 },
  { key: 'has_new_quiz',      label: 'New Quiz',    width: 90 },
]

const PAGE_SIZE = 100

/** A check or cross for a yes/no column. */
function BoolBadge({ value }) {
  return value
    ? <span className={`${styles.badge} ${styles.yes}`}>✓</span>
    : <span className={`${styles.badge} ${styles.no}`}>✗</span>
}

/** Renders one table cell: plain text for the course name and SIS ID, a badge for everything else. */
function Cell({ col, value }) {
  if (col.key === 'course_name' || col.key === 'sis_course_id') {
    return <span className={col.key === 'sis_course_id' ? styles.mono : undefined}>{value}</span>
  }
  return <BoolBadge value={value} />
}

/**
 * The Course Summary table shown after an audit: text and status filters,
 * 100-row pages, and a link to download the full three-sheet Excel report.
 */
export default function ResultsTable({ rows, instance, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (statusFilter === 'missing_any' && r.any_present) return false
      if (statusFilter === 'tab_off' && r.tab_enabled) return false
      if (!q) return true
      return [r.course_name, r.sis_course_id].some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the status filter and jumps back to the first page. */
  function handleStatusChange(val) { setStatusFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course, SIS ID…"
            aria-label="Filter by course or SIS ID"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={statusFilter}
            aria-label="Status filter"
            onChange={e => handleStatusChange(e.target.value)}
          >
            <option value="all">All courses</option>
            <option value="missing_any">Nothing present</option>
            <option value="tab_off">Tab not enabled</option>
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

      <InstanceBanner instance={instance} />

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
                key={`${row.sis_course_id}-${i}`}
                className={`${styles.tr} ${row.any_present ? styles.trYes : styles.trNo}`}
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
