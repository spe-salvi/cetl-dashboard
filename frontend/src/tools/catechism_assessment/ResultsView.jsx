import { useMemo, useState } from 'react'
import styles from './ResultsView.module.css'
import InstanceBanner from '../../shared/components/InstanceBanner.jsx'
import { CAMPUSES } from './CatechismForm.jsx'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "2026-09-06" as "Sep 6". */
export function shortDate(iso) {
  const [, m, d] = (iso || '').split('-').map(Number)
  return m && d ? `${MONTHS[m - 1]} ${d}` : iso || '?'
}

/** The dates the review checked against, one line per campus. */
export function ExpectedDates({ dates }) {
  if (!dates) return null
  return (
    <ul className={styles.expected} aria-label="Dates checked">
      {CAMPUSES.filter(c => dates[c.key]).map(c => {
        const { exam1, exam2 } = dates[c.key]
        return (
          <li key={c.key}>
            <strong>{c.label}:</strong> Exam 1 {shortDate(exam1.open)} – {shortDate(exam1.close)},
            {' '}Exam 2 {shortDate(exam2.open)} – {shortDate(exam2.close)}
          </li>
        )
      })}
    </ul>
  )
}

/** A small "Gaming, Austria" tag for Gaming courses. */
export function CampusTag({ campus }) {
  return campus === 'gaming' ? <span className={styles.tag}>Gaming, Austria</span> : null
}

/** "Sep 6 12:00 AM – Sep 12 11:59 PM" style dates of one exam, or a dash. */
function ExamDates({ exam }) {
  if (!exam) return <span className={styles.dash}>not found</span>
  return (
    <div className={styles.dates}>
      <span><span className={styles.dateLabel}>From</span> {exam.unlock_at_local || '—'}</span>
      <span><span className={styles.dateLabel}>Due</span> {exam.due_at_local || '—'}</span>
      <span><span className={styles.dateLabel}>Until</span> {exam.lock_at_local || '—'}</span>
    </div>
  )
}

/** The issues of a row as a list, or a green "OK". */
function Issues({ issues }) {
  if (!issues || issues.length === 0) {
    return <span className={`${styles.badge} ${styles.ok}`}>OK</span>
  }
  return (
    <ul className={styles.issues}>
      {issues.map((issue, i) => <li key={i}>{issue}</li>)}
    </ul>
  )
}

/** A link to the course in Canvas, opening in a new tab. */
export function CourseLink({ url, children }) {
  return url
    ? <a className={styles.link} href={url} target="_blank" rel="noreferrer">{children}</a>
    : <span>{children}</span>
}

/** The Blueprints table: each Catechism blueprint's exams, sync state and issues. */
function BlueprintTable({ blueprints }) {
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <thead>
          <tr>
            <th className={styles.th}>Blueprint</th>
            <th className={styles.th}>This term</th>
            <th className={styles.th}>Exam 1</th>
            <th className={styles.th}>Exam 2</th>
            <th className={styles.th}>Sync</th>
            <th className={styles.th}>Issues</th>
          </tr>
        </thead>
        <tbody>
          {blueprints.length === 0 ? (
            <tr><td colSpan={6} className={styles.empty}>No Catechism blueprints were found.</td></tr>
          ) : blueprints.map(bp => (
            <tr key={bp.course_id}
                className={`${styles.tr} ${bp.issues.length ? styles.trIssue : styles.trOk} ${bp.sections_this_term ? '' : styles.unused}`}>
              <td className={styles.td}>
                <CourseLink url={bp.url}>{bp.course_code || bp.name}</CourseLink> <CampusTag campus={bp.campus} />
                <div className={styles.sub}>{bp.name}</div>
              </td>
              <td className={styles.td}>
                {bp.sections_this_term
                  ? `${bp.sections_this_term} section${bp.sections_this_term === 1 ? '' : 's'}`
                  : <span className={styles.dim}>Not used this term</span>}
              </td>
              <td className={styles.td}><ExamDates exam={bp.exam1} /></td>
              <td className={styles.td}><ExamDates exam={bp.exam2} /></td>
              <td className={styles.td}>
                <div className={styles.dates}>
                  <span>{bp.unsynced_changes
                    ? `${bp.unsynced_changes} unsynced`
                    : 'Synced'}</span>
                  {bp.last_sync_local && <span className={styles.dim}>Last: {bp.last_sync_local}</span>}
                </div>
              </td>
              <td className={`${styles.td} ${styles.issueCell}`}><Issues issues={bp.issues} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The Sections table, with a text filter and "only sections with issues". */
function SectionTable({ sections }) {
  const [filter, setFilter] = useState('')
  const [onlyIssues, setOnlyIssues] = useState(true)

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    return sections.filter(s => {
      if (onlyIssues && s.issues.length === 0) return false
      if (!q) return true
      return [s.course_code, s.sis_course_id, s.name, s.blueprint]
        .some(v => v?.toString().toLowerCase().includes(q))
    })
  }, [sections, filter, onlyIssues])

  return (
    <>
      <div className={styles.subToolbar}>
        <input
          className={styles.search}
          type="text"
          placeholder="Filter by section, SIS ID, blueprint…"
          aria-label="Filter sections"
          value={filter}
          onChange={e => setFilter(e.target.value)}
        />
        <label className={styles.check}>
          <input type="checkbox" checked={onlyIssues} onChange={e => setOnlyIssues(e.target.checked)} />
          Only sections with issues
        </label>
        <span className={styles.count}>
          {shown.length.toLocaleString()} of {sections.length.toLocaleString()} sections
        </span>
      </div>
      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th className={styles.th}>Section</th>
              <th className={styles.th}>Blueprint</th>
              <th className={styles.th}>Module follows</th>
              <th className={styles.th}>Exam 1 due</th>
              <th className={styles.th}>Exam 2 due</th>
              <th className={styles.th}>Issues</th>
            </tr>
          </thead>
          <tbody>
            {shown.length === 0 ? (
              <tr><td colSpan={6} className={styles.empty}>
                {sections.length === 0 ? 'No THE-101/110/115 sections in this term.' : 'No sections match.'}
              </td></tr>
            ) : shown.map(s => (
              <tr key={s.course_id} className={`${styles.tr} ${s.issues.length ? styles.trIssue : styles.trOk}`}>
                <td className={styles.td}>
                  <CourseLink url={s.url}>{s.course_code}</CourseLink> <CampusTag campus={s.campus} />
                  <div className={styles.sub}>
                    {s.sis_course_id}{s.published ? '' : ' · unpublished'}
                  </div>
                </td>
                <td className={styles.td}>{s.blueprint || <span className={styles.dash}>none</span>}</td>
                <td className={styles.td}>{s.module_after || <span className={styles.dash}>—</span>}</td>
                <td className={styles.td}>{s.exam1?.due_at_local || <span className={styles.dash}>—</span>}</td>
                <td className={styles.td}>{s.exam2?.due_at_local || <span className={styles.dash}>—</span>}</td>
                <td className={`${styles.td} ${styles.issueCell}`}><Issues issues={s.issues} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

/**
 * The finished review: the Blueprints table (Scribe steps 1-18), then the
 * Sections table (steps 19-44), with the Excel download.
 */
export default function ResultsView({ rows, warnings = [], downloadUrl, onReset }) {
  const { term, dates, blueprints, sections, instance } = rows
  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <h3 className={styles.heading}>
          {term?.name ? `Catechism Assessment: ${term.name}` : 'Catechism Assessment'}
        </h3>
        <div className={styles.toolbarRight}>
          {downloadUrl && <a className={styles.download} href={downloadUrl} download>↓ Download Excel</a>}
          <button className={styles.newRun} onClick={onReset}>New review</button>
        </div>
      </div>

      <InstanceBanner instance={instance} />
      <ExpectedDates dates={dates} />

      {warnings.length > 0 && (
        <ul className={styles.warnings} role="status">
          {warnings.map((w, i) => <li key={i}>{w}</li>)}
        </ul>
      )}

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Blueprints</h4>
        <p className={styles.blockDesc}>
          Exam dates against the ones above, locks, sync and associations. Fix these first, then sync.
        </p>
        <BlueprintTable blueprints={blueprints} />
      </section>

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Sections</h4>
        <p className={styles.blockDesc}>
          Clean-up after the sync: module placement, duplicate pages and exams, empty groups and modules.
        </p>
        <SectionTable sections={sections} />
      </section>
    </div>
  )
}
