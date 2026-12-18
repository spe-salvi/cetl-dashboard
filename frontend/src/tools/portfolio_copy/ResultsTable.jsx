import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const PAGE_SIZE = 100

/** Green "Success" or red "Failed" badge for one row. */
function StatusBadge({ success }) {
  return <span className={`${styles.badge} ${success ? styles.yes : styles.errorBadge}`}>{success ? 'Success' : 'Failed'}</span>
}

/** One table cell; shows a dash for empty values (but keeps 0). */
function Cell({ mono, value }) {
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  return <span className={mono ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/**
 * Results table for a finished run: one row per portfolio with a text
 * filter, a status filter, 100-row paging and the xlsx download link.
 * The Email column only appears for search-mode (Tenure & Promotion) runs.
 */
export default function ResultsTable({ rows, isSearchMode, overwrite, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [page, setPage] = useState(0)

  // Overwrite runs add a "Replaces" column: the old course IDs deleted
  // (or, in a dry run, that would be deleted) for each copy.
  const columns = useMemo(() => [
    ...(isSearchMode ? [{ key: 'email', label: 'Email', width: 200 }] : []),
    { key: 'source_code', label: 'Source Code', width: 140, mono: true },
    { key: 'dest_id', label: 'Dest ID', width: 90, mono: true },
    ...(overwrite ? [{ key: 'replaces', label: 'Replaces', width: 120, mono: true }] : []),
    { key: 'status', label: 'Status', width: 100 },
    { key: 'error', label: 'Detail', width: 260 },
  ], [isSearchMode, overwrite])

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      const status = r.success ? 'success' : 'failed'
      if (statusFilter !== 'all' && status !== statusFilter) return false
      if (!q) return true
      return [r.email, r.source_code, r.error].some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and jumps back to page 1. */
  function handleFilterChange(val) { setFilter(val); setPage(0) }
  /** Updates the status filter and jumps back to page 1. */
  function handleStatusChange(val) { setStatusFilter(val); setPage(0) }

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by email, source code, detail…"
            value={filter}
            onChange={e => handleFilterChange(e.target.value)}
          />
          <select className={styles.select} value={statusFilter} onChange={e => handleStatusChange(e.target.value)}>
            <option value="all">All statuses</option>
            <option value="success">Success</option>
            <option value="failed">Failed</option>
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>{filtered.length.toLocaleString()} of {rows.length.toLocaleString()} rows</span>
          {downloadUrl && (
            <a className={styles.download} href={downloadUrl} download>↓ Results xlsx</a>
          )}
          <button className={styles.newRun} onClick={onReset}>New run</button>
        </div>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              {columns.map(col => (
                <th key={col.key} className={styles.th} style={{ minWidth: col.width }}>{col.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className={styles.empty}>
                  {rows.length === 0 ? 'No portfolios were processed.' : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : pageRows.map((row, i) => (
              <tr key={`${row.source_id}-${i}`} className={styles.tr}>
                {columns.map(col => (
                  <td key={col.key} className={styles.td}>
                    {col.key === 'status'
                      ? <StatusBadge success={row.success} />
                      : col.key === 'replaces'
                        ? <Cell mono value={(row.deleted_ids || []).join(', ')} />
                        : <Cell mono={col.mono} value={row[col.key]} />}
                  </td>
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
