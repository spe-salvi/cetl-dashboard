/**
 * ResultsTable — the finished report as a filterable, paginated table, with
 * the Excel download link. Failing students' rows are highlighted.
 */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'sortable_name',       label: 'Name',        width: 180 },
  { key: 'sis_course_id',       label: 'Course',       width: 160 },
  { key: 'current_score',       label: 'Score',         width: 80 },
  { key: 'missing',             label: 'Missing',       width: 80 },
  { key: 'late',                label: 'Late',          width: 70 },
  { key: 'page_views',          label: 'Page Views',    width: 90 },
  { key: 'participations',      label: 'Participations', width: 100 },
  { key: 'last_pageview',       label: 'Last Page View', width: 140 },
  { key: 'last_participation',  label: 'Last Participation', width: 160 },
]

const PAGE_SIZE = 100

/** One table cell: a dash for empty values, monospace for numeric columns. */
function Cell({ col, value }) {
  if (value === null || value === undefined || value === '') return <span className={styles.dash}>—</span>
  const isMono = ['current_score', 'missing', 'late', 'page_views', 'participations'].includes(col.key)
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/**
 * Renders the rows 100 per page. The text filter matches name/course; the level
 * dropdown and "Failing only" box narrow further. Any filter change returns to page 1.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [levelFilter, setLevelFilter] = useState('all')
  const [failingOnly, setFailingOnly] = useState(false)
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (levelFilter !== 'all' && r.level !== levelFilter) return false
      if (failingOnly && !r.failing) return false
      if (!q) return true
      return [r.sortable_name, r.sis_course_id, r.course_name].some(
        v => v?.toString().toLowerCase().includes(q)
      )
    })
  }, [rows, filter, levelFilter, failingOnly])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the level filter and jumps back to the first page. */
  function handleLevelChange(val) { setLevelFilter(val); setPage(0) }
  /** Toggles "Failing only" and jumps back to the first page. */
  function handleFailingToggle(val) { setFailingOnly(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by name, course…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={levelFilter}
            onChange={e => handleLevelChange(e.target.value)}
          >
            <option value="all">All levels</option>
            <option value="undergrad">Undergrad</option>
            <option value="grad">Grad</option>
          </select>
          <label className={styles.failingToggle}>
            <input
              type="checkbox"
              checked={failingOnly}
              onChange={e => handleFailingToggle(e.target.checked)}
            />
            Failing only
          </label>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} students
          </span>
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>
              ↓ Download Excel
            </a>
          )}
          <button className={styles.newAudit} onClick={onReset}>
            New report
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
                    ? 'No report rows were produced.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr
                key={`${row.sis_user_id || row.sortable_name}-${row.sis_course_id}-${i}`}
                className={`${styles.tr} ${row.failing ? styles.failingRow : ''}`}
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
