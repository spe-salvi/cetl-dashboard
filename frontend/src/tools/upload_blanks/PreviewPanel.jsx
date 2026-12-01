import { studentLabel, studentMeta } from './api.js'
import styles from './PreviewPanel.module.css'

/** One "number + label" tile at the top of the preview. */
function Stat({ value, label, highlight }) {
  return (
    <div className={`${styles.stat} ${highlight ? styles.statHighlight : ''}`}>
      <span className={styles.statValue}>{value}</span>
      <span className={styles.statLabel}>{label}</span>
    </div>
  )
}

/** A collapsible list of students under a heading with a count. */
function PeopleList({ title, people, open, empty }) {
  return (
    <details className={styles.group} open={open}>
      <summary className={styles.groupTitle}>{title} <span className={styles.count}>({people.length})</span></summary>
      {people.length === 0 ? (
        <p className={styles.empty}>{empty}</p>
      ) : (
        <ul className={styles.people}>
          {people.map(p => (
            <li key={p.id} className={styles.person}>
              <span>{studentLabel(p)}</span>
              <span className={styles.meta}>{studentMeta(p)}</span>
            </li>
          ))}
        </ul>
      )}
    </details>
  )
}

/**
 * The preview: who would get a blank right now, who's omitted, and who already submitted.
 * Nothing in Canvas has changed at this point.
 */
export default function PreviewPanel({ preview }) {
  const { assignment, student_count: total, targets, omitted, already_submitted: submitted } = preview
  return (
    <div className={styles.panel}>
      <div className={styles.header}>
        <p className={styles.kicker}>Preview — nothing has been uploaded yet</p>
        <h3 className={styles.title}>
          {assignment.html_url
            ? <a href={assignment.html_url} target="_blank" rel="noopener noreferrer">{assignment.name}</a>
            : assignment.name}
        </h3>
      </div>

      <div className={styles.stats}>
        <Stat value={total} label="active students" />
        <Stat value={submitted.length} label="already submitted" />
        <Stat value={omitted.length} label="omitted" />
        <Stat value={targets.length} label="will get a blank" highlight />
      </div>

      <PeopleList title="Will get a blank" people={targets} open
        empty="Nobody — every active student has submitted or is omitted." />
      <PeopleList title="Omitted" people={omitted} empty="No students omitted." />
      <PeopleList title="Already submitted" people={submitted} empty="Nobody has submitted yet." />
    </div>
  )
}
