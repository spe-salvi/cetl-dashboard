import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

/** Table columns in display order (the Excel download has its own column order). */
const COLUMNS = [
  { key: 'name',          label: 'Name',          width: 180 },
  { key: 'login_id',      label: 'Login ID',      width: 140 },
  { key: 'email',         label: 'Email',         width: 220 },
  { key: 'created_at',    label: 'Created',       width: 140 },
  { key: 'last_login',    label: 'Last Login',    width: 140 },
  { key: 'id',            label: 'Canvas ID',     width: 100 },
]

const PAGE_SIZE = 100

/** One table cell: a dash for empty values, monospace for ids and logins. */
function Cell({ col, value }) {
  if (!value) return <span className={styles.dash}>—</span>
  const isMono = col.key === 'login_id' || col.key === 'id'
  return <span className={isMono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/**
 * Results panel: a text filter over name/login/email, a 100-per-page table,
 * the Excel download link, and a button to start a new report.
 */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    if (!q) return rows
    return rows.filter(r =>
      [r.name, r.login_id, r.email].some(v => v?.toString().toLowerCase().includes(q))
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
            placeholder="Filter by name, login, email…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} users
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
                    ? 'No users without an SIS ID were found.'
                    : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.id}-${i}`} className={styles.tr}>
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
