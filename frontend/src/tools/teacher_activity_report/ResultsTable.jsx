import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

// Matches REPORT_COLUMNS in tools/teacher_activity_report/routes.py.
const COLUMNS = [
  { key: 'SIS Course ID',              label: 'Course ID',       width: 130 },
  { key: 'Course Name',                label: 'Course',          width: 180 },
  { key: 'Teacher Name',               label: 'Teacher',         width: 150 },
  { key: 'Student Name',               label: 'Student',         width: 150 },
  { key: 'Current Score',              label: 'Score',           width: 90 },
  { key: 'Last Student Interaction',   label: 'Last Activity',   width: 150 },
  { key: 'Ungraded Assignments',       label: 'Ungraded',        width: 100 },
  { key: 'Professor Comment Count',    label: 'Comments',        width: 100 },
  { key: 'Last Professor Comment',     label: 'Last Comment',    width: 150 },
  { key: 'Last Commented Assignment',  label: 'Commented On',    width: 150 },
]

const PAGE_SIZE = 100

/** One table cell; blanks show a dash. Scraped values may be any text Canvas rendered. */
function Cell({ value }) {
  if (value === null || value === undefined || value === '') {
    return <span className={styles.dash}>—</span>
  }
  return <span title={String(value)}>{String(value)}</span>
}

/**
 * The finished report: a filter box (course, teacher, student), 100-row
 * pages, the Excel download link, and a "New report" button.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    if (!q) return rows
    return rows.filter(r =>
      [r['Course Name'], r['SIS Course ID'], r['Teacher Name'], r['Student Name']]
        .some(v => v?.toString().toLowerCase().includes(q))
    )
  }, [rows, filter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Apply a new filter and jump back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course, teacher, student…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} rows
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
                    ? 'No rows were produced.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={i} className={styles.tr}>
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
