import { useState, useEffect, useRef } from 'react'
import { API_BASE, getJSON, postJSON, studentLabel, studentMeta } from './api.js'
import styles from './SetupForm.module.css'

export const CONFIRM_WORD = 'UPLOAD'
const SEARCH_DELAY_MS = 250

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`
const fmtDate = s => (s ? new Date(s).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : '')

function courseTitle(c) {
  return `${c.sis_course_id || '(no SIS ID)'} — ${c.name || '(no name)'}`
}
function courseMeta(c) {
  return [c.term, c.total_students != null && plural(c.total_students, 'student'), c.course_code, `id ${c.id}`,
    c.workflow_state && c.workflow_state !== 'available' && c.workflow_state]
    .filter(Boolean).join(' · ')
}
function assignmentMeta(a) {
  return [a.due_at && `due ${fmtDate(a.due_at)}`, a.published === false && 'unpublished', `id ${a.id}`]
    .filter(Boolean).join(' · ')
}

/** A clickable list of search results; disabled items show but can't be picked. */
function OptionList({ items, label }) {
  if (!items.length) return null
  return (
    <ul className={styles.options} aria-label={label}>
      {items.map(item => (
        <li key={item.key}>
          <button
            type="button"
            className={`${styles.option} ${item.pressed ? styles.optionPressed : ''}`}
            onClick={item.disabled ? undefined : item.onPick}
            aria-disabled={item.disabled || undefined}
            aria-pressed={item.pressed ?? undefined}
            title={item.disabled ? item.problem : undefined}
          >
            <span className={styles.optionText}>
              <span className={styles.optionTitle}>{item.title}</span>
              {item.meta && <span className={styles.optionMeta}>{item.meta}</span>}
            </span>
            {item.badges?.length > 0 && (
              <span className={styles.badges}>
                {item.badges.map(([text, kind]) => (
                  <span key={text} className={`${styles.badge} ${styles[kind] || ''}`}>{text}</span>
                ))}
              </span>
            )}
          </button>
        </li>
      ))}
    </ul>
  )
}

/** The picked course or assignment, with a Change link. */
function Chosen({ title, meta, onChange, disabled }) {
  return (
    <div className={styles.chosen}>
      <div className={styles.optionText}>
        <span className={styles.optionTitle}>{title}</span>
        <span className={styles.optionMeta}>{meta}</span>
      </div>
      <button type="button" className={styles.linkBtn} onClick={onChange} disabled={disabled}>Change</button>
    </div>
  )
}

/** Runs searches so that only the newest request's answer is used (older ones are dropped). */
function useLatest() {
  const seq = useRef(0)
  return async promise => {
    const mine = ++seq.current
    const value = await promise
    return mine === seq.current ? value : undefined
  }
}

/**
 * The left-hand card: pick a course, an assignment and any students to omit, preview who would
 * get a blank, then confirm and upload. Calls `onPreviewed(preview)` after a preview,
 * `onSelectionChange()` whenever the choices change (so a stale preview is cleared), and
 * `onUpload(payload, setError)` to start the upload.
 */
export default function SetupForm({ preview, onPreviewed, onSelectionChange, onUpload, onAbort, running }) {
  const [terms, setTerms] = useState([])
  const [termsError, setTermsError] = useState('')
  const [termId, setTermId] = useState('')

  const [courseQuery, setCourseQuery] = useState('')
  const [courseResult, setCourseResult] = useState(null)
  const [courseStatus, setCourseStatus] = useState('')
  const [searchingCourses, setSearchingCourses] = useState(false)
  const [course, setCourse] = useState(null)

  const [assignmentQuery, setAssignmentQuery] = useState('')
  const [assignmentResult, setAssignmentResult] = useState(null)
  const [assignmentStatus, setAssignmentStatus] = useState('')
  const [assignment, setAssignment] = useState(null)

  const [studentQuery, setStudentQuery] = useState('')
  const [studentResult, setStudentResult] = useState(null)
  const [studentStatus, setStudentStatus] = useState('')
  const [omit, setOmit] = useState(() => new Map())

  const [previewing, setPreviewing] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [error, setError] = useState('')

  const latestAssignments = useLatest()
  const latestStudents = useLatest()

  useEffect(() => {
    getJSON(`${API_BASE}/terms`)
      .then(list => {
        setTerms(list)
        const current = list.find(t => t.current)
        if (current) setTermId(String(current.id))
      })
      .catch(() => setTermsError('Could not load the term list — searching all terms.'))
  }, [])

  /** Any change to the choices makes an existing preview (and its confirmation) stale. */
  function selectionChanged() {
    setConfirmText('')
    setError('')
    onSelectionChange?.()
  }

  // Assignment and student lists load when a course is picked, and re-filter as you type.
  useEffect(() => {
    if (!course) return undefined
    const t = setTimeout(async () => {
      setAssignmentStatus('Searching…')
      try {
        const r = await latestAssignments(getJSON(`${API_BASE}/courses/${course.id}/assignments`, { query: assignmentQuery.trim() }))
        if (!r) return
        setAssignmentResult(r)
        const n = r.options.length
        setAssignmentStatus(!n ? (assignmentQuery ? 'No assignments matched.' : 'This course has no assignments.')
          : assignmentQuery ? `${plural(n, 'match')}, best first` : plural(n, 'assignment'))
      } catch (err) {
        setAssignmentStatus('')
        setError(err.message)
      }
    }, assignmentQuery ? SEARCH_DELAY_MS : 0)
    return () => clearTimeout(t)
  }, [course?.id, assignmentQuery]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!course) return undefined
    const t = setTimeout(async () => {
      setStudentStatus('Searching…')
      try {
        const r = await latestStudents(getJSON(`${API_BASE}/courses/${course.id}/students`, { query: studentQuery.trim() }))
        if (!r) return
        setStudentResult(r)
        const n = r.options.length
        setStudentStatus(!n ? (studentQuery ? 'No students matched.' : 'This course has no active students.')
          : `${studentQuery ? `${plural(n, 'match')}, best first` : plural(n, 'active student')} — click to omit`)
      } catch (err) {
        setStudentStatus('')
        setError(err.message)
      }
    }, studentQuery ? SEARCH_DELAY_MS : 0)
    return () => clearTimeout(t)
  }, [course?.id, studentQuery]) // eslint-disable-line react-hooks/exhaustive-deps

  /** Picks a course and clears everything that depended on the previous one. */
  function chooseCourse(c) {
    setCourse(c)
    setCourseResult(null)
    setCourseStatus('')
    setAssignment(null)
    setAssignmentQuery('')
    setAssignmentResult(null)
    setStudentQuery('')
    setStudentResult(null)
    setOmit(new Map())
    selectionChanged()
  }

  function clearCourse() {
    setCourse(null)
    setAssignment(null)
    setAssignmentResult(null)
    setStudentResult(null)
    setOmit(new Map())
    selectionChanged()
  }

  async function searchCourses(e) {
    e.preventDefault()
    const query = courseQuery.trim()
    if (!query) return
    setError('')
    setSearchingCourses(true)
    setCourseStatus('Searching…')
    setCourseResult(null)
    try {
      const r = await getJSON(`${API_BASE}/courses`, { query, term_id: termId })
      if (r.match) { chooseCourse(r.match); return }
      setCourseResult(r)
      setCourseStatus(!r.options.length
        ? (termId ? 'No courses matched in this term. Try "All terms".' : 'No courses matched.')
        : `${plural(r.options.length, 'matching course')} — pick one:`)
    } catch (err) {
      setCourseStatus('')
      setError(err.message)
    } finally {
      setSearchingCourses(false)
    }
  }

  function toggleOmit(s) {
    setOmit(prev => {
      const next = new Map(prev)
      if (next.has(s.id)) next.delete(s.id)
      else next.set(s.id, s)
      return next
    })
    selectionChanged()
  }

  async function runPreview() {
    setError('')
    setConfirmText('')
    setPreviewing(true)
    try {
      const body = await postJSON(`${API_BASE}/preview`, {
        course_id: course.id, assignment_id: assignment.id, omit_ids: [...omit.keys()],
      })
      onPreviewed?.(body)
    } catch (err) {
      setError(err.message)
      onSelectionChange?.()
    } finally {
      setPreviewing(false)
    }
  }

  function startUpload(e) {
    e.preventDefault()
    if (!preview?.targets?.length) return
    if (confirmText.trim().toUpperCase() !== CONFIRM_WORD) {
      setError(`Type ${CONFIRM_WORD} in the confirmation box to upload.`)
      return
    }
    setError('')
    onUpload({
      course_id: course.id,
      assignment_id: assignment.id,
      omit_ids: [...omit.keys()],
      student_ids: preview.targets.map(s => s.id),
    }, setError)
  }

  const locked = running || previewing
  const targets = preview?.targets?.length ?? 0

  return (
    <form className={styles.form} onSubmit={startUpload}>
      {/* Step 1: course */}
      <section className={styles.step}>
        <h4 className={styles.stepTitle}><span className={styles.stepNum}>1</span> Course</h4>
        {course ? (
          <Chosen title={courseTitle(course)} meta={courseMeta(course)} onChange={clearCourse} disabled={locked} />
        ) : (
          <>
            <div className={styles.field}>
              <label className={styles.label} htmlFor="ub_term">Term</label>
              <select id="ub_term" className={styles.input} value={termId}
                onChange={e => setTermId(e.target.value)} disabled={locked}>
                <option value="">All terms</option>
                {terms.map(t => (
                  <option key={t.id} value={t.id}>{t.name}{t.sis_term_id ? ` (${t.sis_term_id})` : ''}</option>
                ))}
              </select>
              {termsError && <p className={styles.hint}>{termsError}</p>}
            </div>
            <div className={styles.field}>
              <label className={styles.label} htmlFor="ub_course">SIS ID, course code or name</label>
              <div className={styles.searchRow}>
                <input id="ub_course" className={styles.input} type="text" placeholder="e.g. HST-106"
                  value={courseQuery} onChange={e => setCourseQuery(e.target.value)}
                  onKeyDown={e => { if (e.key === 'Enter') searchCourses(e) }}
                  disabled={locked} autoComplete="off" />
                <button type="button" className={styles.secondary} onClick={searchCourses}
                  disabled={locked || searchingCourses || !courseQuery.trim()}>Search</button>
              </div>
            </div>
            {courseStatus && <p className={styles.status}>{courseStatus}</p>}
            <OptionList label="Matching courses" items={(courseResult?.options || []).map(c => ({
              key: c.id, title: courseTitle(c), meta: courseMeta(c), onPick: () => chooseCourse(c),
            }))} />
          </>
        )}
      </section>

      {/* Step 2: assignment */}
      <section className={`${styles.step} ${course ? '' : styles.stepLocked}`}>
        <h4 className={styles.stepTitle}><span className={styles.stepNum}>2</span> Assignment</h4>
        {assignment ? (
          <Chosen title={assignment.name || '(no name)'} meta={assignmentMeta(assignment)}
            onChange={() => { setAssignment(null); selectionChanged() }} disabled={locked} />
        ) : course && (
          <>
            <div className={styles.field}>
              <label className={styles.label} htmlFor="ub_assignment">Search by name</label>
              <input id="ub_assignment" className={styles.input} type="text" placeholder="e.g. Reflective essay"
                value={assignmentQuery} onChange={e => setAssignmentQuery(e.target.value)}
                disabled={locked} autoComplete="off" />
            </div>
            {assignmentStatus && <p className={styles.status}>{assignmentStatus}</p>}
            <OptionList label="Assignments" items={(assignmentResult?.options || []).map(a => ({
              key: a.id, title: a.name || '(no name)', meta: assignmentMeta(a),
              disabled: !a.uploadable, problem: a.problem,
              badges: [assignmentResult.match?.id === a.id && ['best match', 'best'],
                !a.uploadable && ['no file uploads', 'bad']].filter(Boolean),
              onPick: () => { setAssignment(a); selectionChanged() },
            }))} />
          </>
        )}
      </section>

      {/* Step 3: students to omit */}
      <section className={`${styles.step} ${course ? '' : styles.stepLocked}`}>
        <h4 className={styles.stepTitle}>
          <span className={styles.stepNum}>3</span> Students to omit <span className={styles.optional}>optional</span>
        </h4>
        {course && (
          <>
            <div className={styles.field}>
              <label className={styles.label} htmlFor="ub_student">Name or SIS ID</label>
              <input id="ub_student" className={styles.input} type="text" placeholder="e.g. Smith"
                value={studentQuery} onChange={e => setStudentQuery(e.target.value)}
                disabled={locked} autoComplete="off" />
            </div>
            {omit.size > 0 && (
              <div className={styles.chips} aria-label="Omitted students">
                {[...omit.values()].map(s => (
                  <span key={s.id} className={styles.chip}>
                    {studentLabel(s)}
                    <button type="button" className={styles.chipX} onClick={() => toggleOmit(s)}
                      aria-label={`Don't omit ${studentLabel(s)}`} disabled={locked}>×</button>
                  </span>
                ))}
              </div>
            )}
            {studentStatus && <p className={styles.status}>{studentStatus}</p>}
            <OptionList label="Students" items={(studentResult?.options || []).map(s => ({
              key: s.id, title: studentLabel(s), meta: studentMeta(s), pressed: omit.has(s.id),
              badges: [omit.has(s.id) ? ['omitted', 'bad'] : ['omit', '']],
              onPick: () => toggleOmit(s),
            }))} />
          </>
        )}
      </section>

      <div className={styles.actions}>
        <button type="button" className={styles.secondary} onClick={runPreview}
          disabled={!course || !assignment || locked}>
          {previewing ? 'Loading…' : 'Preview'}
        </button>
      </div>

      {preview && targets === 0 && (
        <p className={styles.notice}>Nobody needs a blank — every active student has submitted or is omitted.</p>
      )}

      {preview && targets > 0 && (
        <div className={styles.confirm}>
          <p className={styles.warnBox}>
            This submits a blank PDF on behalf of <strong>{plural(targets, 'student')}</strong> for
            {' '}“{preview.assignment?.name}”. It can't be undone from the dashboard.
          </p>
          <div className={styles.field}>
            <label className={styles.label} htmlFor="ub_confirm">Type {CONFIRM_WORD} to confirm</label>
            <input id="ub_confirm" className={styles.input} type="text" value={confirmText}
              onChange={e => setConfirmText(e.target.value)} disabled={running} autoComplete="off" />
          </div>
        </div>
      )}

      {error && <p className={styles.error}>{error}</p>}

      {preview && targets > 0 && (
        <div className={styles.actions}>
          <button className={styles.submit} type="submit"
            disabled={running || confirmText.trim().toUpperCase() !== CONFIRM_WORD}>
            {running ? 'Uploading…' : `Upload ${plural(targets, 'blank')}`}
          </button>
          {running && <button className={styles.abort} type="button" onClick={onAbort}>Abort</button>}
        </div>
      )}
    </form>
  )
}
