import styles from './ResultsView.module.css'
import InstanceBanner from '../../shared/components/InstanceBanner.jsx'
import own from './UpdateView.module.css'
import { CampusTag, CourseLink } from './ResultsView.jsx'

/** One Canvas change and how it went: ✓, or ✕ with Canvas's error. */
function Step({ step }) {
  return (
    <li className={step.ok ? own.stepOk : own.stepFailed}>
      <span aria-hidden="true">{step.ok ? '✓' : '✕'}</span> {step.label}
      {!step.ok && step.error && <div className={own.stepError}>{step.error}</div>}
    </li>
  )
}

/** A list of steps, or a dash when there were none. */
function Steps({ steps, empty = 'Nothing to change' }) {
  if (!steps || steps.length === 0) return <span className={styles.dim}>{empty}</span>
  return <ul className={own.stepList}>{steps.map((s, i) => <Step key={i} step={s} />)}</ul>
}

/**
 * What Apply did: each blueprint's changes, associations and sync, then
 * each section's clean-up, with anything left to look at by hand.
 */
export default function OutcomeView({ outcome, warnings = [], onReset }) {
  const { term, blueprints, sections, instance } = outcome
  const toCheck = sections.filter(s => s.notes.length || s.steps.some(st => !st.ok))
  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <h3 className={styles.heading}>Update applied{term?.name ? `: ${term.name}` : ''}</h3>
        <div className={styles.toolbarRight}>
          <button className={styles.newRun} onClick={onReset}>Done</button>
        </div>
      </div>

      <InstanceBanner instance={instance} />

      {warnings.length > 0 && (
        <ul className={styles.warnings} role="status">
          {warnings.map((w, i) => <li key={i}>{w}</li>)}
        </ul>
      )}

      <p className={styles.blockDesc}>
        Run a review with the same dates to check the result.
        {toCheck.length > 0 && ` ${toCheck.length} section${toCheck.length === 1 ? ' needs' : 's need'} a look (below).`}
      </p>

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Blueprints</h4>
        <ul className={own.planList}>
          {blueprints.map(bp => (
            <li key={bp.course_id} className={own.planItem}>
              <div>
                <CourseLink url={bp.url}>{bp.label}</CourseLink>
                {' '}{bp.synced
                  ? <span className={`${styles.badge} ${styles.ok}`}>Synced</span>
                  : <span className={own.notSynced}>Not synced</span>}
              </div>
              <Steps steps={bp.steps} />
            </li>
          ))}
        </ul>
      </section>

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Sections</h4>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th className={styles.th}>Section</th>
                <th className={styles.th}>Blueprint</th>
                <th className={styles.th}>Changes</th>
                <th className={styles.th}>To check by hand</th>
              </tr>
            </thead>
            <tbody>
              {sections.map(s => {
                const flagged = s.notes.length || s.steps.some(st => !st.ok)
                return (
                  <tr key={s.course_id} className={`${styles.tr} ${flagged ? styles.trIssue : styles.trOk}`}>
                    <td className={styles.td}>
                      <CourseLink url={s.url}>{s.course_code}</CourseLink> <CampusTag campus={s.campus} />
                    </td>
                    <td className={styles.td}>{s.blueprint || <span className={styles.dash}>none</span>}</td>
                    <td className={styles.td}><Steps steps={s.steps} empty="Already clean" /></td>
                    <td className={`${styles.td} ${styles.issueCell}`}>
                      {s.notes.length
                        ? <ul className={styles.issues}>{s.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
                        : <span className={styles.dash}>—</span>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
