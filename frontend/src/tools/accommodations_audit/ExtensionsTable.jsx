/**
 * Results of the stand-alone "Extensions & attempts" report: every student
 * whose quiz dates are later than they would otherwise be (their section's
 * dates, or everyone's), or who has additional
 * attempts, filterable and paged, with the Excel download. No CAS standard
 * is involved. (Overrides with the same or earlier dates, and quizzes
 * assigned only to one student, are left out by the backend.)
 */
import { useState, useMemo } from 'react'
import styles from './ResultsTable.module.css'

const KIND_LABELS = {
  date_extension: 'Date extension',
  extra_attempt:  'Additional attempts',
}

const PAGE_SIZE = 100

/** Short local date-time for a Canvas ISO timestamp, or null. */
export function formatDate(iso) {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  })
}

/** One-line description of what the student was given. */
export function describeGrant(row) {
  const d = row.details || {}
  if (row.accommodation_type === 'extra_attempt') {
    const n = d.extra_attempts ?? 0
    return `+${n} attempt${n === 1 ? '' : 's'}`
  }
  const parts = []
  if (d.due_at) parts.push(`Due ${formatDate(d.due_at)}`)
  if (d.lock_at) parts.push(`until ${formatDate(d.lock_at)}`)
  else if (row.quiz_lock_at) parts.push('no close date')
  if (d.unlock_at) parts.push(`opens ${formatDate(d.unlock_at)}`)
  if (parts.length === 0) parts.push('No dates set')
  // The dates the student would otherwise get: their section's when the quiz
  // has dates per section, else everyone's.
  const whose = d.compared_with === 'section' ? 'their section' : 'everyone'
  const usual = row.quiz_due_at ? ` (${whose}: due ${formatDate(row.quiz_due_at)})` : ''
  return parts.join(', ') + usual
}

/**
 * Filters by text and kind, shows 100 rows per page, and offers the Excel
 * download and a "New report" reset.
 */
export default function ExtensionsTable({ rows, downloadUrl, onReset }) {
  const [filter, setFilter] = useState('')
  const [kind, setKind] = useState('all')
  const [page, setPage] = useState(0)

  const counts = useMemo(() => ({
    date_extension: rows.filter(r => r.accommodation_type === 'date_extension').length,
    extra_attempt:  rows.filter(r => r.accommodation_type === 'extra_attempt').length,
    students: new Set(rows.map(r => r.sis_user_id || r.user_id)).size,
  }), [rows])

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return rows.filter(r => {
      if (kind !== 'all' && r.accommodation_type !== kind) return false
      if (!q) return true
      return [r.user_name, r.sis_user_id, r.course_name, r.course_code, r.quiz_title, r.term_name]
        .some(v => v?.toLowerCase().includes(q))
    })
  }, [rows, filter, kind])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <input
            className={styles.search}
            type="text"
            placeholder="Filter by student, course, quiz…"
            value={filter}
            onChange={e => { setFilter(e.target.value); setPage(0) }}
          />
          <select
            className={styles.select}
            aria-label="Kind"
            value={kind}
            onChange={e => { setKind(e.target.value); setPage(0) }}
          >
            <option value="all">Extensions and attempts</option>
            <option value="date_extension">Date extensions ({counts.date_extension})</option>
            <option value="extra_attempt">Additional attempts ({counts.extra_attempt})</option>
          </select>
        </div>
        <div className={styles.toolbarRight}>
          <span className={styles.count}>
            {filtered.length.toLocaleString()} of {rows.length.toLocaleString()} rows
            · {counts.students.toLocaleString()} student{counts.students === 1 ? '' : 's'}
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
              <th className={styles.th} style={{ minWidth: 180 }}>Student</th>
              <th className={styles.th} style={{ minWidth: 100 }}>SIS ID</th>
              <th className={styles.th} style={{ minWidth: 200 }}>Course</th>
              <th className={styles.th} style={{ minWidth: 180 }}>Quiz</th>
              <th className={styles.th} style={{ minWidth: 80 }}>Engine</th>
              <th className={styles.th} style={{ minWidth: 150 }}>Granted</th>
              <th className={styles.th} style={{ minWidth: 280 }}>Details</th>
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={7} className={styles.empty}>
                  {rows.length === 0
                    ? 'No student has a later quiz date or additional attempts in this scope.'
                    : 'No rows match the current filters.'}
                </td>
              </tr>
            ) : pageRows.map((r, i) => {
              return (
                <tr key={`${r.user_id}-${r.quiz_id}-${r.accommodation_type}-${i}`} className={styles.tr}>
                  <td className={styles.td}>{r.user_name || <span className={styles.dash}>—</span>}</td>
                  <td className={styles.td}><span className={styles.mono}>{r.sis_user_id}</span></td>
                  <td className={styles.td}>
                    {r.course_name || <span className={styles.dash}>—</span>}
                    {r.course_code && <span className={styles.dim}> · {r.course_code}</span>}
                  </td>
                  <td className={styles.td}>{r.quiz_title || <span className={styles.dash}>—</span>}</td>
                  <td className={styles.td}><span className={styles.mono}>{r.engine}</span></td>
                  <td className={styles.td}>
                    <span className={`${styles.badge} ${styles.yes}`}>
                      {KIND_LABELS[r.accommodation_type] || r.accommodation_type}
                    </span>
                  </td>
                  <td className={styles.td}>
                    {describeGrant(r)}
                  </td>
                </tr>
              )
            })}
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
