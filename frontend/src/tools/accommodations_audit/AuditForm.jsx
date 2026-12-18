/**
 * The scope form shared by both modes: scope fields (term/course/quiz/user,
 * each an ID or a name) and engine. In the CAS comparison mode it also has
 * the accommodation types and the term-sweep option.
 */
import { useState } from 'react'
import styles from './AuditForm.module.css'

const ENGINES = [
  { value: 'all',     label: 'Both engines' },
  { value: 'classic', label: 'Classic only' },
  { value: 'new',     label: 'New only' },
]

// The accommodations the CAS report can approve. Extra attempts and date
// extensions aren't here: they're the separate extensions report.
const TYPES = [
  { value: 'extra_time',  label: 'Extra time' },
  { value: 'split_test',  label: 'Split test (divided into parts)' },
  { value: 'spell_check', label: 'Spell check' },
]

/**
 * Validates the scope locally (mirroring the backend's 422 rules) and calls
 * `onSubmit(payload, setError)` so server-side validation errors can land
 * back in this form.
 *
 * `mode` is 'comparison' (default) or 'extensions'. In comparison mode, with
 * a stored report, a term-only search audits just the report's courses
 * unless "Sweep the entire term" is ticked.
 */
export default function AuditForm({
  onSubmit, onAbort, disabled, running, hasReport = false, mode = 'comparison',
}) {
  const isComparison = mode === 'comparison'
  const [scope, setScope] = useState({
    term: '', course: '', quiz: '', user: '',
  })
  const [sweepTerm, setSweepTerm] = useState(false)
  const [engine, setEngine]  = useState('all')
  const [types, setTypes]    = useState(TYPES.map(t => t.value))
  const [error, setError]    = useState('')

  /** Adds or removes one accommodation type from the selection. */
  function toggleType(value) {
    setTypes(prev =>
      prev.includes(value) ? prev.filter(t => t !== value) : [...prev, value]
    )
  }

  /** Returns an error message for an invalid form, or '' if it can be submitted. */
  function validate() {
    const hasTerm   = !!scope.term.trim()
    const hasCourse = !!scope.course.trim()
    const hasQuiz   = !!scope.quiz.trim()
    const hasUser   = !!scope.user.trim()

    if (!hasTerm && !hasCourse && !hasQuiz && !hasUser)
      return 'Enter at least one scope field.'
    if (hasQuiz && !hasCourse)
      return 'Quiz requires a course.'
    // A course name is searched within one term (every semester has a CHM-115).
    if (hasCourse && !hasTerm && !/^[+-]?\d+$/.test(scope.course.trim()))
      return "A course name needs a term. Enter the term, or the course's Canvas ID."
    if (isComparison && types.length === 0)
      return 'Select at least one accommodation type.'
    return ''
  }

  const termOnly = !!scope.term.trim() && !scope.course.trim()
    && !scope.quiz.trim() && !scope.user.trim()
  const narrowed = !!scope.course.trim() || !!scope.quiz.trim() || !!scope.user.trim()

  /** Builds the POST body from the non-empty, trimmed fields and hands it to onSubmit. */
  function handleSubmit(e) {
    e.preventDefault()
    const err = validate()
    if (err) { setError(err); return }
    setError('')

    const payload = isComparison ? { engine, types } : { engine }
    if (scope.term.trim())   payload.term   = scope.term.trim()
    if (scope.course.trim()) payload.course = scope.course.trim()
    if (scope.quiz.trim())   payload.quiz   = scope.quiz.trim()
    if (scope.user.trim())   payload.user   = scope.user.trim()
    if (isComparison && termOnly && sweepTerm) payload.sweep_term = true

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.grid}>
        {[
          { key: 'term',   label: 'Term',   placeholder: '117  or  "Spring 2026"' },
          { key: 'course', label: 'Course', placeholder: '12977  or  "CHM-115" (with a term)' },
          { key: 'quiz',   label: 'Quiz',   placeholder: '48379  or  "Midterm"' },
          { key: 'user',   label: 'User',   placeholder: '99118  or  "Testerson"' },
        ].map(({ key, label, placeholder }) => (
          <div className={styles.field} key={key}>
            <label className={styles.label} htmlFor={`${mode}-${key}`}>{label}</label>
            <input
              id={`${mode}-${key}`}
              className={styles.input}
              type="text"
              placeholder={placeholder}
              value={scope[key]}
              onChange={e => setScope(s => ({ ...s, [key]: e.target.value }))}
              disabled={disabled}
              autoComplete="off"
            />
          </div>
        ))}
      </div>

      {isComparison && hasReport && termOnly && (
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={sweepTerm}
            onChange={e => setSweepTerm(e.target.checked)}
            disabled={disabled}
          />
          Sweep the entire term (slower — also finds extra time in courses the report doesn't list)
        </label>
      )}

      {isComparison && hasReport && (
        <p className={styles.scopeHint}>
          {termOnly && !sweepTerm && 'Will check the courses listed in the Center for Student Success report for this term.'}
          {termOnly && sweepTerm && 'Will check every course in the term.'}
          {narrowed && 'Searching only what you entered — just the matching part of the Center for Student Success report is compared.'}
        </p>
      )}

      {!isComparison && (
        <p className={styles.scopeHint}>
          Lists every student whose quiz due or close date is later than everyone else's,
          and every student given additional attempts. Assignments that aren't quizzes are
          not included. New Quizzes take longer: their attempts are read from the New Quiz
          service, where the Moderate page saves them.
        </p>
      )}

      <div className={styles.options}>
        <fieldset className={styles.fieldset}>
          <legend className={styles.legend}>Engine</legend>
          <div className={styles.radioGroup}>
            {ENGINES.map(({ value, label }) => (
              <label key={value} className={styles.radio}>
                <input
                  type="radio"
                  name={`${mode}-engine`}
                  value={value}
                  checked={engine === value}
                  onChange={() => setEngine(value)}
                  disabled={disabled}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>

        {isComparison && (
          <fieldset className={styles.fieldset}>
            <legend className={styles.legend}>Check these accommodations</legend>
            <div className={styles.checkGroup}>
              {TYPES.map(({ value, label }) => (
                <label key={value} className={styles.check}>
                  <input
                    type="checkbox"
                    checked={types.includes(value)}
                    onChange={() => toggleType(value)}
                    disabled={disabled}
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>
        )}
      </div>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : isComparison ? 'Run audit' : 'Run report'}
        </button>
        {running && (
          <button
            className={styles.abort}
            type="button"
            onClick={onAbort}
          >
            Abort
          </button>
        )}
      </div>
    </form>
  )
}
