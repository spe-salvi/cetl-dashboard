/**
 * ResultsTable — the students with no course activity as a filterable,
 * paginated table, with the Excel download link.
 */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'sortable_name', label: 'Name',        width: 180 },
  { key: 'sis_user_id',   label: 'SIS User ID', width: 110 },
  { key: 'email',         label: 'Email',       width: 200 },
  { key: 'sis_course_id', label: 'Course',      width: 160 },
  { key: 'course_name',   label: 'Course Name', width: 200 },
  { key: 'mom_email',      label: 'Mom Email',            width: 200 },
  { key: 'dad_email',      label: 'Dad Email',            width: 200 },
  { key: 'guardian_email', label: 'Legal Guardian Email', width: 200 },
]

const PAGE_SIZE = 100

/** One table cell: a dash for empty values. */
function Cell({ value }) {
  if (value === null || value === undefined || value === '') return <span className={styles.dash}>—</span>
  return <span title={String(value)}>{value}</span>
}

/**
 * Renders the rows 100 per page. The text filter matches name, email or
 * course; changing it returns to page 1.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    if (!q) return rows
    return rows.filter(r =>
      [r.sortable_name, r.email, r.sis_course_id, r.course_name].some(
        v => v?.toString().toLowerCase().includes(q)
      )
    )
  }, [rows, filter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by name, email, course…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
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
                    ? 'Every enrolled student has opened their GK course.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.sis_user_id || row.sortable_name}-${row.sis_course_id}-${i}`} className={styles.tr}>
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
