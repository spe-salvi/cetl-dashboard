import styles from './UpdateView.module.css'
import { CourseLink, ReviewList, count } from './PlanView.jsx'
import InstanceBanner from '../../shared/components/InstanceBanner.jsx'

/** One Canvas change and how it went: ✓, or ✕ with Canvas's error. */
function Step({ step }) {
  return (
    <li className={step.ok ? styles.stepOk : styles.stepFailed}>
      <span aria-hidden="true">{step.ok ? '✓' : '✕'}</span> {step.label}
      {!step.ok && step.error && <div className={styles.stepError}>{step.error}</div>}
    </li>
  )
}

/**
 * What Apply did: each course's changes with ✓ or ✕, and what to look at
 * by hand, with a link to the course's LockDown Browser tab.
 */
export default function OutcomeView({ outcome, warnings = [], onReset }) {
  const { courses, instance } = outcome
  const flagged = c => c.notes.length > 0 || c.review?.length > 0 || c.steps.some(s => !s.ok)
  const toCheck = courses.filter(flagged)
  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <h3 className={styles.heading}>Update applied: {count(courses.length, 'course')}</h3>
        <div className={styles.toolbarRight}>
          <button className={styles.button} onClick={onReset}>Done</button>
        </div>
      </div>

      <InstanceBanner instance={instance} />

      {warnings.length > 0 && (
        <ul className={styles.warnings} role="status">
          {warnings.map((w, i) => <li key={i}>{w}</li>)}
        </ul>
      )}

      <p className={styles.intro}>
        Run an audit of the same terms to check the result.
        {toCheck.length > 0 && ` ${count(toCheck.length, 'course')} ${toCheck.length === 1 ? 'needs' : 'need'} a look (below).`}
      </p>

      <section className={styles.block}>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th className={styles.th}>Course</th>
                <th className={styles.th}>Changes</th>
                <th className={styles.th}>To check by hand</th>
              </tr>
            </thead>
            <tbody>
              {courses.map(c => (
                <tr key={c.course_id} className={`${styles.tr} ${flagged(c) ? styles.trIssue : styles.trOk}`}>
                  <td className={`${styles.td} ${styles.courseCell}`}>
                    <CourseLink url={c.url}>{c.course_name}</CourseLink>
                    <div className={styles.sub}>{c.sis_course_id}</div>
                  </td>
                  <td className={`${styles.td} ${styles.wideCell}`}>
                    {c.steps.length === 0
                      ? <span className={styles.dim}>Nothing changed</span>
                      : <ul className={styles.stepList}>{c.steps.map((s, i) => <Step key={i} step={s} />)}</ul>}
                  </td>
                  <td className={`${styles.td} ${styles.wideCell}`}>
                    {c.notes.length === 0 && !c.review?.length ? <span className={styles.dash}>—</span> : (
                      <ul className={styles.list}>{c.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
                    )}
                    <ReviewList review={c.review} />
                    {c.ldb_url && c.notes.some(n => n.startsWith('Check in LockDown Browser')) && (
                      <a className={styles.link} href={c.ldb_url} target="_blank" rel="noreferrer">
                        Open LockDown Browser in this course
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
