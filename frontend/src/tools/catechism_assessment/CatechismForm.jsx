import { useState } from 'react'
import CanvasInstancePicker, { onInstance } from '../../shared/components/CanvasInstancePicker.jsx'
import styles from './CatechismForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/** The two campuses whose exams fall on different dates; online sections follow the main campus's. */
export const CAMPUSES = [
  { key: 'main',   label: 'Main campus & online' },
  { key: 'gaming', label: 'Gaming, Austria' },
]
/** The courses an update can cover; all are ticked to start. */
export const COURSES = ['101', '110', '115']
const EXAMS = [1, 2]
const ENDS = [
  { key: 'open',  label: 'opens' },
  { key: 'close', label: 'closes' },
]

/** All eight dates blank: { main: { exam1: { open: '', close: '' }, ... }, gaming: ... }. */
function blankDates() {
  const dates = {}
  for (const { key } of CAMPUSES) {
    dates[key] = {}
    for (const n of EXAMS) dates[key][`exam${n}`] = { open: '', close: '' }
  }
  return dates
}

/**
 * Returns the first problem with the entered dates, or ''. ISO dates
 * (YYYY-MM-DD) compare correctly as strings.
 */
export function validateDates(dates) {
  for (const { key, label } of CAMPUSES) {
    const campus = dates[key]
    for (const n of EXAMS) {
      const { open, close } = campus[`exam${n}`]
      if (!open || !close) return `Enter both dates for ${label} Exam ${n}.`
      if (close < open) return `${label} Exam ${n} closes before it opens.`
    }
    if (campus.exam2.open <= campus.exam1.close) {
      return `${label} Exam 2 must open after Exam 1 closes.`
    }
  }
  return ''
}

/**
 * Sidebar form for the Catechism Assessment: the term, and when each exam
 * opens and closes on each campus. In "review" mode every blueprint and
 * section is checked against these dates; in "update" mode the courses to
 * cover are also chosen, and the button prepares the update.
 *
 * `instances` (from GET /instances) adds a Live / Beta / Test choice of
 * Canvas, shown only when there is more than one; the choice is kept
 * across both modes and sent as `instance` when it isn't Live.
 */
export default function CatechismForm({ onSubmit, onAbort, disabled, running, mode = 'review', instances = [] }) {
  const [instance, setInstance] = useState('live')
  const [termId, setTermId] = useState('')
  const [dates, setDates] = useState(blankDates)
  const [courses, setCourses] = useState(COURSES)
  const [error, setError] = useState('')
  const isUpdate = mode === 'update'
  const onLive = instance === 'live'
  const suffix = onInstance(instances, instance)

  /** Ticks or unticks one course. */
  function toggleCourse(course, checked) {
    setCourses(cs => COURSES.filter(c => (c === course ? checked : cs.includes(c))))
  }

  /** Sets one of the eight dates. */
  function setDate(campus, exam, end, value) {
    setDates(d => ({
      ...d,
      [campus]: { ...d[campus], [exam]: { ...d[campus][exam], [end]: value } },
    }))
  }

  /** Validates, then submits `{ term_id, dates }` to the page. */
  function handleSubmit(e) {
    e.preventDefault()
    if (!termId) { setError('Pick a term.'); return }
    if (!/^\d+$/.test(termId)) { setError('The term ID must be a whole number.'); return }
    const dateError = validateDates(dates)
    if (dateError) { setError(dateError); return }
    if (isUpdate && courses.length === 0) { setError('Tick at least one course.'); return }
    setError('')
    const payload = isUpdate ? { term_id: Number(termId), dates, courses } : { term_id: Number(termId), dates }
    if (!onLive) payload.instance = instance
    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <CanvasInstancePicker id="catechism_canvas" instances={instances} value={instance}
                            onChange={setInstance} disabled={disabled} />

      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_id">Term</label>
        <TermPicker
          id="term_id"
          className={styles.input}
          value={termId}
          onChange={setTermId}
          disabled={disabled}
        />
        <p className={styles.hint}>
          {isUpdate
            ? 'The ticked courses’ blueprints and sections are updated (GK sections are skipped).'
            : 'Its THE-101, THE-110 and THE-115 sections are checked (GK sections are skipped).'}
        </p>
      </div>

      {isUpdate && (
        <fieldset className={styles.fieldset} disabled={disabled}>
          <legend className={styles.legend}>Courses</legend>
          <div className={styles.courseRow}>
            {COURSES.map(course => (
              <label key={course} className={styles.courseCheck}>
                <input
                  type="checkbox"
                  checked={courses.includes(course)}
                  onChange={e => toggleCourse(course, e.target.checked)}
                />
                THE-{course}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {CAMPUSES.map(campus => (
        <fieldset key={campus.key} className={styles.fieldset} disabled={disabled}>
          <legend className={styles.legend}>{campus.label}</legend>
          <div className={styles.dateGrid}>
            {EXAMS.map(n => ENDS.map(end => {
              const id = `${campus.key}_exam${n}_${end.key}`
              return (
                <div key={id} className={styles.field}>
                  <label className={styles.label} htmlFor={id}>Exam {n} {end.label}</label>
                  <input
                    id={id}
                    type="date"
                    className={styles.input}
                    aria-label={`${campus.label} Exam ${n} ${end.label}`}
                    value={dates[campus.key][`exam${n}`][end.key]}
                    onChange={e => setDate(campus.key, `exam${n}`, end.key, e.target.value)}
                  />
                </div>
              )
            }))}
          </div>
        </fieldset>
      ))}
      <p className={styles.hint}>
        Exams open at 12:00 AM on the open date and are due and close at 11:59 PM on the close date,
        Eastern time. {isUpdate
          ? 'The blueprints are set to these dates.'
          : 'Every blueprint and section is checked against these dates.'}
      </p>

      {error && <p className={styles.error} role="alert">{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {isUpdate
            ? (running ? 'Preparing…' : `Prepare update${suffix}`)
            : (running ? 'Running…' : `Run review${suffix}`)}
        </button>
        {running && (
          <button className={styles.abort} type="button" onClick={onAbort}>
            Abort
          </button>
        )}
      </div>
    </form>
  )
}
