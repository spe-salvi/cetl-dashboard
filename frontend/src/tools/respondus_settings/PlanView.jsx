import styles from './UpdateView.module.css'
import InstanceBanner from '../../shared/components/InstanceBanner.jsx'

/** A link to a Canvas page, opened in a new tab. */
export function CourseLink({ url, children }) {
  if (!url) return children
  return <a className={styles.link} href={url} target="_blank" rel="noreferrer">{children}</a>
}

/** What a person should check in a course: shown as "Check by hand" in the plan and outcome. */
export function ReviewList({ review }) {
  if (!review?.length) return null
  return (
    <div className={styles.review}>
      <strong>Check by hand</strong>
      <ul className={styles.list}>{review.map((r, i) => <li key={i}>{r}</li>)}</ul>
    </div>
  )
}

/** Plural helper: "1 course", "3 courses". */
export function count(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

/**
 * The prepared update: every course with Respondus exams that needs
 * changes, each with a box to leave it out, its changes and what the audit
 * found; then the courses already set up. One button applies it.
 */
export default function PlanView({ plan, skip, onToggle, onSetSkip, onApply, onReset, applying }) {
  const { source, courses, stats, instance } = plan
  const onLive = !instance || instance.key === 'live'
  const toChange = courses.filter(c => c.actions.length > 0 && !c.error)
  const failed = courses.filter(c => c.error)
  const settled = courses.filter(c => c.actions.length === 0 && !c.error)
  const settledToReview = settled.filter(c => c.review?.length > 0)
  const chosen = toChange.filter(c => !skip.includes(c.course_id))
  const changes = chosen.reduce((n, c) => n + c.actions.length, 0)
  const copiesQuiz = chosen.some(c => c.actions.some(a => a.kind === 'copy_quiz'))

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <h3 className={styles.heading}>
          Update: {count(stats.with_exams, 'course')} with Respondus exams
        </h3>
        <div className={styles.toolbarRight}>
          <button className={styles.button} onClick={onReset} disabled={applying}>Start over</button>
        </div>
      </div>

      <InstanceBanner instance={instance} />

      <div className={styles.intro}>
        <p>
          Only courses with Respondus exams are changed
          {stats.no_exams > 0 && ` (${count(stats.no_exams, 'course')} without any are left alone)`}.
          Missing guides and practice quizzes are copied from{' '}
          <CourseLink url={source.url}>{source.name || `course ${source.course_id}`}</CourseLink>.
        </p>
        <p>
          A course keeps the guide and practice quiz only for the quiz types (Classic, New Quizzes) its
          exams use; another type’s guide (every copy) and “Test out” practice quiz are deleted from the course.
        </p>
        <p>
          A practice quiz is recognised by “Test out” in its title or, failing that, by sitting in the
          Respondus module. Courses where that is a guess, or where a copied practice quiz may duplicate
          one under another name, are marked <strong>Check by hand</strong>
          {stats.to_review > 0 && ` (${count(stats.to_review, 'course')})`}.
        </p>
        <p>
          Canvas can’t turn LockDown Browser on for a quiz: after the update, check each copied practice
          quiz in the course’s LockDown Browser tab (the outcome lists them).
        </p>
      </div>

      {source.missing?.length > 0 && (
        <ul className={styles.warnings} role="status">
          {source.missing.map(name => (
            <li key={name}>The source course’s “{source.module}” module has no “{name}”, so it can’t be copied.</li>
          ))}
        </ul>
      )}

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Courses to change</h4>
        <p className={styles.blockDesc}>
          Untick a course to leave it out. Each course is read again just before it is changed.
        </p>
        {toChange.length > 0 && (
          <div className={styles.blockDesc}>
            <button className={styles.button} type="button" disabled={applying} onClick={() => onSetSkip([])}>
              Tick all
            </button>{' '}
            <button className={styles.button} type="button" disabled={applying}
                    onClick={() => onSetSkip(toChange.map(c => c.course_id))}>
              Untick all
            </button>
          </div>
        )}
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th className={styles.th}>Change</th>
                <th className={styles.th}>Course</th>
                <th className={styles.th}>Changes</th>
                <th className={styles.th}>Before the update</th>
              </tr>
            </thead>
            <tbody>
              {toChange.length === 0 ? (
                <tr><td colSpan={4} className={styles.empty}>Every course with Respondus exams is already set up.</td></tr>
              ) : toChange.map(c => {
                const included = !skip.includes(c.course_id)
                return (
                  <tr key={c.course_id} className={`${styles.tr} ${included ? styles.trIssue : styles.trSkipped}`}>
                    <td className={styles.td}>
                      <input
                        type="checkbox"
                        aria-label={`Change ${c.course_name} (${c.sis_course_id})`}
                        checked={included}
                        disabled={applying}
                        onChange={() => onToggle(c.course_id)}
                      />
                    </td>
                    <td className={`${styles.td} ${styles.courseCell}`}>
                      <CourseLink url={c.url}>{c.course_name}</CourseLink>
                      <div className={styles.sub}>{c.sis_course_id}</div>
                      <div className={styles.sub}>{c.engines.join(' + ')}</div>
                    </td>
                    <td className={`${styles.td} ${styles.wideCell}`}>
                      <ul className={styles.list}>{c.actions.map((a, i) => <li key={i}>{a.label}</li>)}</ul>
                      {c.notes.map((n, i) => <div key={i} className={styles.note}>{n}</div>)}
                      <ReviewList review={c.review} />
                    </td>
                    <td className={`${styles.td} ${styles.wideCell}`}>
                      <ul className={styles.list}>{c.issues.map((n, i) => <li key={i}>{n}</li>)}</ul>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      {(settled.length > 0 || failed.length > 0) && (
        <section className={styles.block}>
          <h4 className={styles.blockTitle}>Not changed</h4>
          {failed.length > 0 && (
            <ul className={`${styles.warnings}`}>
              {failed.map(c => <li key={c.course_id}>{c.sis_course_id}: could not be read ({c.error})</li>)}
            </ul>
          )}
          {settled.length > 0 && (
            <details className={styles.others}>
              <summary>
                {count(settled.length, 'course')} already set up
                {settledToReview.length > 0 && ` (${settledToReview.length} to check by hand)`}
              </summary>
              <ul className={styles.list}>
                {settled.map(c => (
                  <li key={c.course_id}>
                    <CourseLink url={c.url}>{c.course_name}</CourseLink> <span className={styles.sub}>{c.sis_course_id}</span>
                    {c.notes.map((n, i) => <div key={i} className={styles.note}>{n}</div>)}
                    <ReviewList review={c.review} />
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>
      )}

      <div className={styles.applyBar}>
        <p className={styles.applySummary}>
          {count(chosen.length, 'course')}, {count(changes, 'change')}
          {skip.length > 0 && `; ${count(toChange.length - chosen.length, 'course')} left out`}.
          {copiesQuiz && ' Practice-quiz copies take a minute or two each.'}
          {' '}Canvas is changed right away; this can’t be undone from here.
        </p>
        <button className={styles.apply} onClick={onApply} disabled={applying || chosen.length === 0}>
          {applying ? 'Applying…' : onLive ? 'Apply update' : `Apply update on ${instance.label}`}
        </button>
      </div>
    </div>
  )
}
