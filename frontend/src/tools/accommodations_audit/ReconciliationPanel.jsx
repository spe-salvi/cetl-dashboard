/**
 * "CAS comparison" tab: what the Center for Student Success approved
 * versus what Canvas has, as summary counts and a filterable findings table.
 */
import { useState, useMemo, useRef } from 'react'
import { useReconciliation, RECONCILE_STATE } from './useReconciliation.js'
import styles from './ReconciliationPanel.module.css'

const KIND_META = {
  ok:                 { label: 'OK',             tone: 'ok' },
  missing:            { label: 'Missing',        tone: 'missing' },
  extra:              { label: 'Extra',          tone: 'extra' },
  possible_match:     { label: 'Possible match', tone: 'review' },
  ambiguous_course:   { label: 'Ambiguous course', tone: 'review' },
  unmatched_student:  { label: 'Unmatched student', tone: 'review' },
  course_not_in_scope:{ label: 'Not in scope',   tone: 'review' },
}

// Default view groups everything that isn't a clean "ok" — the headline
// of a reconciliation is what needs attention, not what's already fine.
const NEEDS_ATTENTION = new Set([
  'missing', 'extra', 'possible_match', 'ambiguous_course', 'unmatched_student',
  'course_not_in_scope',
])

const TYPE_LABELS = {
  extra_time:  'Extra time',
  split_test:  'Split test',
  spell_check: 'Spell check',
}

const PAGE_SIZE = 100

/** Coloured label for a finding kind (OK, Missing, Extra, ...). */
function KindBadge({ kind }) {
  const meta = KIND_META[kind] || { label: kind, tone: 'review' }
  return <span className={`${styles.badge} ${styles[meta.tone]}`}>{meta.label}</span>
}

/** One count in the summary row above the findings table. */
function SummaryPill({ label, value, tone }) {
  return (
    <div className={`${styles.pill} ${styles[tone]}`}>
      <span className={styles.pillValue}>{value.toLocaleString()}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * One-off comparison form, shown only when the audit ran without a stored
 * report: pick an .xlsx and post it to /{jobId}/reconcile via `onRun`.
 */
function UploadForm({ jobId, onRun, state, error }) {
  const [file, setFile] = useState(null)
  const inputRef = useRef(null)

  const isRunning = state === RECONCILE_STATE.RUNNING

  /** Runs the comparison with the chosen file. */
  function handleSubmit(e) {
    e.preventDefault()
    if (file) onRun(file)
  }

  return (
    <form className={styles.uploadForm} onSubmit={handleSubmit}>
      <div className={styles.uploadRow}>
        <input
          ref={inputRef}
          type="file"
          accept=".xlsx"
          disabled={isRunning}
          onChange={e => setFile(e.target.files?.[0] || null)}
          className={styles.fileInput}
          id="gold-standard-file"
        />
        <label htmlFor="gold-standard-file" className={styles.fileLabel}>
          {file ? file.name : 'Choose the Center for Student Success approved-accommodations report (.xlsx)…'}
        </label>
        <button
          type="submit"
          className={styles.runBtn}
          disabled={!file || isRunning}
        >
          {isRunning ? 'Reconciling…' : 'Run reconciliation'}
        </button>
      </div>
      {error && (
        <p className={styles.formError}>{error}</p>
      )}
    </form>
  )
}

/** One sentence on how many report rows were read, approved, and relevant to Canvas. */
function LoadStats({ stats }) {
  return (
    <p className={styles.loadStats}>
      Parsed {stats.total_rows.toLocaleString()} rows from the report —{' '}
      {stats.approved_rows.toLocaleString()} approved,{' '}
      {stats.canvas_relevant_rows.toLocaleString()} relevant to this audit
      {stats.unparseable_course_rows > 0 && (
        <> ({stats.unparseable_course_rows.toLocaleString()} with a course we couldn't parse)</>
      )}.
    </p>
  )
}

/**
 * Paged table of findings. Starts on "Needs attention" (everything except
 * OK); can be switched to all findings or a single kind, and text-filtered.
 */
function FindingsTable({ findings }) {
  const [filter, setFilter] = useState('')
  const [kindFilter, setKindFilter] = useState('needs_attention')
  const [page, setPage] = useState(0)

  const filtered = useMemo(() => {
    const q = filter.toLowerCase()
    return findings.filter(f => {
      if (kindFilter === 'needs_attention' && !NEEDS_ATTENTION.has(f.kind)) return false
      if (kindFilter !== 'all' && kindFilter !== 'needs_attention' && f.kind !== kindFilter) return false
      if (!q) return true
      return [f.student_name, f.student_id, f.course_key, f.course_name, f.quiz_title]
        .some(v => v?.toLowerCase().includes(q))
    })
  }, [findings, filter, kindFilter])

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE)
  const pageRows = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  /** Updates the text filter and returns to page 1. */
  function handleFilterChange(v) { setFilter(v); setPage(0) }
  /** Updates the kind filter and returns to page 1. */
  function handleKindChange(v) { setKindFilter(v); setPage(0) }

  return (
    <div className={styles.tableSection}>
      <div className={styles.toolbar}>
        <input
          className={styles.search}
          type="text"
          placeholder="Filter by student, course, quiz…"
          value={filter}
          onChange={e => handleFilterChange(e.target.value)}
        />
        <select
          className={styles.select}
          value={kindFilter}
          onChange={e => handleKindChange(e.target.value)}
        >
          <option value="needs_attention">Needs attention</option>
          <option value="all">All findings</option>
          {Object.entries(KIND_META).map(([kind, meta]) => (
            <option key={kind} value={kind}>{meta.label}</option>
          ))}
        </select>
        <span className={styles.count}>
          {filtered.length.toLocaleString()} of {findings.length.toLocaleString()}
        </span>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th className={styles.th}>Kind</th>
              <th className={styles.th}>Student</th>
              <th className={styles.th}>SIS ID</th>
              <th className={styles.th}>Course</th>
              <th className={styles.th}>Quiz</th>
              <th className={styles.th}>Type</th>
              <th className={styles.th}>Note</th>
            </tr>
          </thead>
          <tbody>
            {pageRows.length === 0 ? (
              <tr>
                <td colSpan={7} className={styles.empty}>
                  {findings.length === 0
                    ? 'No Canvas-relevant approvals were found in the uploaded report.'
                    : 'No findings match the current filters.'}
                </td>
              </tr>
            ) : pageRows.map((f, i) => (
              <tr key={`${f.request_id || 'extra'}-${f.quiz_id}-${i}`} className={styles.tr}>
                <td className={styles.td}><KindBadge kind={f.kind} /></td>
                <td className={styles.td}>{f.student_name || <span className={styles.dash}>—</span>}</td>
                <td className={styles.td}><span className={styles.mono}>{f.student_id}</span></td>
                <td className={styles.td}>
                  {f.course_name
                    ? (f.course_key ? `${f.course_name} · ${f.course_key}` : f.course_name)
                    : (f.course_key || <span className={styles.dash}>—</span>)}
                </td>
                <td className={styles.td}>{f.quiz_title || <span className={styles.dash}>—</span>}</td>
                <td className={styles.td}>{TYPE_LABELS[f.accommodation_type] || f.accommodation_type}</td>
                <td className={styles.td}>
                  {f.note ? <span className={styles.note} title={f.note}>{f.note}</span> : <span className={styles.dash}>—</span>}
                </td>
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

/** Says how many report rows were compared and how many fell outside this audit's scope. */
function ScopeNote({ scope }) {
  if (!scope) return null
  const { report_rows_total: total, report_rows_compared: compared } = scope
  return (
    <p className={styles.loadStats}>
      Compared {compared.toLocaleString()} of {total.toLocaleString()} report rows
      {scope.report_rows_out_of_scope > 0 && (
        <> — the other {scope.report_rows_out_of_scope.toLocaleString()} fall outside this search</>
      )}.
    </p>
  )
}

/**
 * Comparison of Canvas against the approved-accommodations report.
 *
 * `comparison` is the result that ran automatically with the audit (the
 * report was uploaded beforehand). Without it -- the audit ran before any
 * report was stored -- the panel falls back to a one-off upload.
 */
export default function ReconciliationPanel({ jobId, comparison }) {
  const { state, result, error, runReconciliation, reset } = useReconciliation(jobId)
  const shown = comparison || (state === RECONCILE_STATE.DONE ? result : null)

  return (
    <div className={styles.card}>
      <div className={styles.header}>
        <h3 className={styles.title}>Comparison with the Center for Student Success report</h3>
        <p className={styles.subtitle}>
          {comparison
            ? <>Checked against <strong>{comparison.report_filename || 'the uploaded report'}</strong>:
                what the Center for Student Success approved versus what Canvas actually has.</>
            : <>No report was uploaded when this audit ran. Upload one in the sidebar for
                future audits, or compare against a file now.</>}
        </p>
      </div>

      {!comparison && (
        <UploadForm jobId={jobId} onRun={runReconciliation} state={state} error={error} />
      )}

      {shown && (
        <div className={styles.results}>
          <LoadStats stats={shown.gold_standard_load} />
          <ScopeNote scope={shown.scope} />

          <div className={styles.summaryRow}>
            <SummaryPill label="OK"      value={shown.summary.ok}      tone="ok" />
            <SummaryPill label="Missing" value={shown.summary.missing} tone="missing" />
            <SummaryPill label="Extra"   value={shown.summary.extra}   tone="extra" />
            <SummaryPill
              label="Needs review"
              value={
                (shown.summary.possible_match || 0)
                + shown.summary.ambiguous_course
                + shown.summary.unmatched_student
                + shown.summary.course_not_in_scope
              }
              tone="review"
            />
          </div>

          <FindingsTable findings={shown.findings} />

          {!comparison && (
            <button className={styles.resetBtn} onClick={reset}>
              Upload a different report
            </button>
          )}
        </div>
      )}
    </div>
  )
}
