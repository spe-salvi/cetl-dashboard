import { useMemo } from 'react'
import styles from './ResultsView.module.css'
import InstanceBanner from '../../shared/components/InstanceBanner.jsx'
import own from './UpdateView.module.css'
import { ExpectedDates, CampusTag, CourseLink } from './ResultsView.jsx'

/** The blueprint each section goes with: the person's choice if made, else the plan's. */
export function finalChoices(sections, choices) {
  const out = {}
  for (const s of sections) {
    out[s.course_id] = Object.prototype.hasOwnProperty.call(choices, s.course_id) ? choices[s.course_id] : s.choice
  }
  return out
}

/** The Canvas changes one blueprint gets, as plain sentences, given which sections go with it. */
export function blueprintSteps(bp, sections, chosen) {
  const changes = bp.changes || {}
  const steps = []
  for (const exam of changes.exams || []) {
    if (exam.set_dates) steps.push(`Exam ${exam.exam} dates: ${exam.from} → ${exam.to}`)
    if (exam.lock) steps.push(`Lock Exam ${exam.exam}`)
  }
  if (changes.module_move) steps.push(`Move the Catechism Assessment module after ${changes.module_move.after}`)
  const others = changes.remove_other_terms || []
  if (others.length) {
    steps.push(`Remove ${others.length} course${others.length === 1 ? '' : 's'} from other terms`
      + ` (${others.map(c => c.course_code || c.course_id).join(', ')})`)
  }
  const added = sections.filter(s => chosen[s.course_id] === bp.course_id && s.current_blueprint_id !== bp.course_id)
  if (added.length) steps.push(`Add ${added.length} section${added.length === 1 ? '' : 's'}`)
  steps.push('Sync')
  return steps
}

/**
 * The prepared update: what changes on each blueprint that gets sections,
 * then every section with the blueprint it goes with (a dropdown, already
 * set where the rules are clear). One button applies it all.
 */
export default function PlanView({ plan, choices, onChoose, onApply, onReset, applying }) {
  const { term, dates, blueprints, sections, instance } = plan
  const onLive = !instance || instance.key === 'live'
  const chosen = useMemo(() => finalChoices(sections, choices), [sections, choices])
  const used = blueprints.filter(bp => Object.values(chosen).includes(bp.course_id))
  const label = id => blueprints.find(b => b.course_id === id)?.label || `Course ${id}`
  const skipped = sections.filter(s => chosen[s.course_id] == null)
  const moving = sections.filter(s => chosen[s.course_id] != null && s.current_blueprint_id != null
    && chosen[s.course_id] !== s.current_blueprint_id)
  const toClean = sections.length - skipped.length

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <h3 className={styles.heading}>
          Update{term?.name ? `: ${term.name}` : ''} (THE-{plan.courses.join(', THE-')})
        </h3>
        <div className={styles.toolbarRight}>
          <button className={styles.newRun} onClick={onReset} disabled={applying}>Start over</button>
        </div>
      </div>

      <InstanceBanner instance={instance} />
      <ExpectedDates dates={dates} />

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Blueprints</h4>
        <p className={styles.blockDesc}>
          Set first, then the associations are updated and each blueprint is synced.
        </p>
        {used.length === 0 ? (
          <p className={styles.empty}>No section has a blueprint, so nothing will change.</p>
        ) : (
          <ul className={own.planList}>
            {used.map(bp => (
              <li key={bp.course_id} className={own.planItem}>
                <div>
                  <CourseLink url={bp.url}>{bp.label}</CourseLink> <CampusTag campus={bp.campus} />
                </div>
                <ul className={own.stepList}>
                  {blueprintSteps(bp, sections, chosen).map(step => <li key={step}>{step}</li>)}
                  {(bp.changes?.notes || []).map(note => <li key={note} className={own.note}>{note}</li>)}
                </ul>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={styles.block}>
        <h4 className={styles.blockTitle}>Sections</h4>
        <p className={styles.blockDesc}>
          After the sync, each section is cleaned up: duplicate exams and information pages without the
          lock icon, empty “Assignments” and “CCC Assessments” groups and empty Catechism modules are
          deleted, and the module is moved right after Week 2.
        </p>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th className={styles.th}>Section</th>
                <th className={styles.th}>Now</th>
                <th className={styles.th}>Blueprint</th>
                <th className={styles.th}>Before the update</th>
              </tr>
            </thead>
            <tbody>
              {sections.length === 0 ? (
                <tr><td colSpan={4} className={styles.empty}>No sections of these courses in this term.</td></tr>
              ) : sections.map(s => {
                const value = chosen[s.course_id]
                return (
                  <tr key={s.course_id}
                      className={`${styles.tr} ${value == null || s.note ? styles.trIssue : styles.trOk}`}>
                    <td className={styles.td}>
                      <CourseLink url={s.url}>{s.course_code}</CourseLink> <CampusTag campus={s.campus} />
                      {!s.published && <div className={styles.sub}>unpublished</div>}
                    </td>
                    <td className={styles.td}>{s.current_blueprint || <span className={styles.dash}>none</span>}</td>
                    <td className={styles.td}>
                      <select
                        className={own.select}
                        aria-label={`Blueprint for ${s.course_code}`}
                        value={value == null ? '' : String(value)}
                        disabled={applying}
                        onChange={e => onChoose(s.course_id, e.target.value === '' ? null : Number(e.target.value))}
                      >
                        <option value="">Don’t update</option>
                        {s.options.map(o => <option key={o.course_id} value={String(o.course_id)}>{o.label}</option>)}
                      </select>
                      {s.note && <div className={own.note}>{s.note}</div>}
                      {value != null && s.current_blueprint_id != null && value !== s.current_blueprint_id && (
                        <div className={own.note}>
                          Moves from {s.current_blueprint}: {label(value)} copies all of its content in
                        </div>
                      )}
                    </td>
                    <td className={`${styles.td} ${styles.issueCell}`}>
                      {s.error
                        ? <span className={styles.dim}>Could not read: {s.error}</span>
                        : s.issues.length === 0
                          ? <span className={`${styles.badge} ${styles.ok}`}>OK</span>
                          : <ul className={styles.issues}>{s.issues.map((i, n) => <li key={n}>{i}</li>)}</ul>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>

      <div className={own.applyBar}>
        <p className={own.applySummary}>
          {used.length} blueprint{used.length === 1 ? '' : 's'} and {toClean} section{toClean === 1 ? '' : 's'}
          {skipped.length > 0 && `; ${skipped.length} section${skipped.length === 1 ? '' : 's'} left as they are`}
          {moving.length > 0 && `; ${moving.length} moving to another blueprint`}.
          Canvas is changed right away; this can’t be undone from here.
        </p>
        <button className={own.apply} onClick={onApply} disabled={applying || used.length === 0}>
          {applying ? 'Applying…' : onLive ? 'Apply update' : `Apply update on ${instance.label}`}
        </button>
      </div>
    </div>
  )
}
