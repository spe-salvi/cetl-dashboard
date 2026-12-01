/** Results panel for canvas_string_search: filterable, paged table of matches plus the Excel download. */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'item_name',     label: 'Item',        width: 200 },
  { key: 'item_type',     label: 'Type',        width: 110 },
  { key: 'course_sis_id', label: 'Course',      width: 150 },
  { key: 'search_term',   label: 'Term',        width: 120 },
  { key: 'string_in',     label: 'Found In',    width: 130 },
  { key: 'num_appears',   label: 'Occurrences', width: 100 },
]

const PAGE_SIZE = 100

/** One table cell; empty values show a dash, IDs and counts use a monospace font. */
function Cell({ col, value }) {
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  const isMono = col.key === 'course_sis_id' || col.key === 'num_appears'
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/** Table of matched items with a text filter, an item-type filter, and 100-row pages. */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('all')
  const [page, setPage] = useState(0)

  const types = useMemo(() => [...new Set(rows.map(r => r.item_type))].sort(), [rows])

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (typeFilter !== 'all' && r.item_type !== typeFilter) return false
      if (!q) return true
      return [r.item_name, r.course_sis_id, r.search_term].some(
        v => v?.toString().toLowerCase().includes(q)
      )
    })
  }, [rows, filter, typeFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the item-type filter and jumps back to page 1. */
  function handleTypeChange(val) { setTypeFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by item, course, term…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select
            className={styles.select}
            value={typeFilter}
            onChange={e => handleTypeChange(e.target.value)}
          >
            <option value="all">All item types</option>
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
            New search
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
                    ? 'No matches were found.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.course_id}-${row.item_type}-${i}`} className={styles.tr}>
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}>
                    {col.key === 'item_name' && row.item_url ? (
                      <a href={row.item_url} target="_blank" rel="noreferrer">{row.item_name}</a>
                    ) : (
                      <Cell col={col} value={row[col.key]} />
                    )}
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
