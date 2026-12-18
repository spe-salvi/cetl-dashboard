/**
 * Results table for a finished Clarity scan: text and Clarity-type filters,
 * 100-row pages, the Excel download link, and a "New scan" button. The course
 * and assignment cells link to the item in Canvas (opened in a new tab).
 */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'course_id',        label: 'Course (SIS ID)', width: 170, urlKey: 'course_url' },
  { key: 'assignment_name',  label: 'Assignment',      width: 220, urlKey: 'assignment_url' },
  { key: 'clarity_type',     label: 'Clarity Type',    width: 140 },
  { key: 'assignment_id',    label: 'Assignment ID',   width: 110 },
]

const PAGE_SIZE = 100

/**
 * One table cell; id columns use a monospace font, and a column with a urlKey
 * links to that URL in a new tab. An empty value shows a dash, unless the cell
 * has a link: then the link text says what it opens (a course with no SIS ID).
 */
function Cell({ col, value, url }) {
  const empty = !value && value !== 0
  if (empty && !url) return <span className={styles.dash}>—</span>
  const isMono = col.key === 'course_id' || col.key === 'assignment_id'
  const text = empty ? `Open ${col.key === 'course_id' ? 'course' : 'assignment'}` : value
  const content = <span className={isMono ? styles.mono : undefined} title={String(text)}>{text}</span>
  if (!url) return content
  return <a className={styles.link} href={url} target="_blank" rel="noreferrer">{content}</a>
}

/** Filterable, paginated list of the Clarity assignments the scan found. */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('all')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (typeFilter !== 'all' && r.clarity_type !== typeFilter) return false
      if (!q) return true
      return [r.course_id, r.assignment_name].some(
        v => v?.toString().toLowerCase().includes(q)
      )
    })
  }, [rows, filter, typeFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Update the text filter and jump back to the first page. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Update the Clarity-type filter and jump back to the first page. */
  function handleTypeChange(val) { setTypeFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by course or assignment…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={typeFilter}
            onChange={e => handleTypeChange(e.target.value)}
          >
            <option value="all">All Clarity types</option>
            <option value="Writing Clarity">Writing Clarity</option>
            <option value="Standard Clarity">Standard Clarity</option>
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} assignments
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
                    ? 'No Turnitin Clarity assignments were found.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.assignment_id}-${i}`} className={styles.tr}>
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}>
                    <Cell col={col} value={row[col.key]} url={col.urlKey ? row[col.urlKey] : null} />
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
