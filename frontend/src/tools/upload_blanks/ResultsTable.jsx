import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const COLUMNS = [
  { key: 'sortable_name', label: 'Student',    width: 200 },
  { key: 'sis_user_id',   label: 'SIS ID',     width: 110 },
  { key: 'status',        label: 'Status',     width: 100 },
  { key: 'detail',        label: 'Detail',     width: 240 },
  { key: 'submitted_at',  label: 'Submitted',  width: 160 },
  { key: 'student_id',    label: 'Canvas ID',  width: 100 },
]

const STATUS_LABELS = { uploaded: 'Uploaded', failed: 'Failed', skipped: 'Skipped' }
const MONO = new Set(['sis_user_id', 'student_id', 'submitted_at'])

/** Colored label for one student's outcome. */
function StatusBadge({ status }) {
  const cls = { uploaded: styles.yes, failed: styles.errorBadge, skipped: styles.no }[status] || ''
  return <span className={`${styles.badge} ${cls}`}>{STATUS_LABELS[status] || status}</span>
}

/** One table cell: a badge for status, a dash for empty values, otherwise the text. */
function Cell({ col, row }) {
  const value = col.key === 'sortable_name' ? (row.sortable_name || row.name) : row[col.key]
  if (col.key === 'status') return <StatusBadge status={value} />
  if (!value && value !== 0) return <span className={styles.dash}>—</span>
  return <span className={MONO.has(col.key) ? styles.mono : undefined} title={String(value)}>{value}</span>
}

/** The results table: one row per student, with a search box, a status filter and the Excel link. */
export default function ResultsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false
      if (!q) return true
      return [r.name, r.sortable_name, r.sis_user_id, r.login_id, r.detail]
        .some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [rows, filter, statusFilter])

  const present = useMemo(() => new Set(rows.map(r => r.status)), [rows])

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input className={styles.search} type="text" placeholder="Filter by student, SIS ID, detail…"
            value={filter} onChange={e => setFilter(e.target.value)} />
          <select className={styles.select} value={statusFilter} onChange={e => setStatusFilter(e.target.value)}
            aria-label="Status">
            <option value="all">All statuses</option>
            {['uploaded', 'failed', 'skipped'].filter(s => present.has(s)).map(s => (
              <option key={s} value={s}>{STATUS_LABELS[s]}</option>
            ))}
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>{filtered.length} of {rows.length} students</span>
          {downloadUrl && <a className={styles.download} href={downloadUrl} download>↓ Download Excel</a>}
          <button className={styles.newAudit} onClick={onReset}>New upload</button>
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
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={COLUMNS.length} className={styles.empty}>
                  {rows.length === 0 ? 'Nobody needed a blank.' : 'No rows match the current filter.'}
                </td>
              </tr>
            ) : filtered.map(row => (
              <tr key={row.student_id} className={styles.tr}>
                {COLUMNS.map(col => (
                  <td key={col.key} className={styles.td}><Cell col={col} row={row} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
