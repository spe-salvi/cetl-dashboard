/**
 * Forms for Portfolio Provisioning: a single-hire form (with an inline
 * candidate picker when Canvas returns more than one match) and a batch
 * upload form, switched by tabs. Dry run is on by default in both.
 */
import { useState } from 'react'
import styles from './PortfolioProvisioningForm.module.css'

/**
 * Single-hire form. Submits { professor, department, dry_run } plus any
 * candidate picks made so far, so resolving the professor and then the
 * department takes two picks rather than looping on the first question.
 */
export function SingleHireForm({ onSubmit, loading, result, onReset }) {
  const [professor, setProfessor] = useState('')
  const [department, setDepartment] = useState('')
  const [dryRun, setDryRun] = useState(true)
  const [error, setError] = useState('')
  // Override IDs picked from earlier ambiguity rounds; cleared when the inputs change.
  const [overrides, setOverrides] = useState({})

  /** Validate both inputs are filled and submit, carrying any earlier picks. */
  function handleSubmit(e) {
    e.preventDefault()
    if (!professor.trim() || !department.trim()) {
      setError('Enter both a professor and a department.')
      return
    }
    setError('')
    onSubmit({ professor: professor.trim(), department: department.trim(), dry_run: dryRun, ...overrides })
  }

  /** Re-submit with the chosen candidate's ID as the matching override. */
  function handlePick(candidateId) {
    const which = result?.status === 'ambiguous_professor' ? 'user_id_override' : 'sub_account_id_override'
    const next = { ...overrides, [which]: candidateId }
    setOverrides(next)
    onSubmit({
      professor: professor.trim(),
      department: department.trim(),
      dry_run: dryRun,
      ...next,
    })
  }

  const ambiguous = result?.status === 'ambiguous_professor' || result?.status === 'ambiguous_department'

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="professor">Professor</label>
        <input
          id="professor"
          className={styles.input}
          type="text"
          placeholder="Name, email, username, or SIS ID"
          value={professor}
          onChange={e => { setProfessor(e.target.value); setOverrides({}); onReset() }}
          disabled={loading}
        />
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="department">Department</label>
        <input
          id="department"
          className={styles.input}
          type="text"
          placeholder="e.g. History"
          value={department}
          onChange={e => { setDepartment(e.target.value); setOverrides({}); onReset() }}
          disabled={loading}
        />
      </div>

      <label className={styles.checkboxRow}>
        <input
          type="checkbox"
          checked={dryRun}
          onChange={e => setDryRun(e.target.checked)}
          disabled={loading}
        />
        <span>
          Dry run
          <span className={styles.checkboxHint}> — resolves professor and department without creating a course.</span>
        </span>
      </label>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={loading}>
          {loading ? 'Working…' : dryRun ? 'Preview (dry run)' : 'Provision course'}
        </button>
      </div>

      {ambiguous && (
        <div className={styles.candidateBox}>
          <p>
            {result.status === 'ambiguous_professor' ? 'Professor' : 'Department'} is ambiguous — pick one:
          </p>
          <div className={styles.candidateList}>
            {result.candidates.map(c => (
              <button
                key={c.id}
                type="button"
                className={styles.candidateBtn}
                onClick={() => handlePick(c.id)}
              >
                {c.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </form>
  )
}

/**
 * Batch form: an .xlsx file, how to read the Professor/Department columns
 * (search terms or raw Canvas IDs), and dry run. Shows Abort while running.
 */
export function BatchForm({ onSubmit, onAbort, disabled, running }) {
  const [file, setFile] = useState(null)
  const [dryRun, setDryRun] = useState(true)
  const [professorMode, setProfessorMode] = useState('search')
  const [departmentMode, setDepartmentMode] = useState('search')
  const [error, setError] = useState('')

  /** Require a file, then hand it and the options to the page (which passes setError for 422s). */
  function handleSubmit(e) {
    e.preventDefault()
    if (!file) {
      setError('Choose an Excel file.')
      return
    }
    setError('')
    onSubmit(file, { dry_run: dryRun, professor_mode: professorMode, department_mode: departmentMode }, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="file">Excel file</label>
        <input
          id="file"
          className={styles.fileInput}
          type="file"
          accept=".xlsx"
          onChange={e => setFile(e.target.files?.[0] || null)}
          disabled={disabled}
        />
        <p className={styles.hint}>
          Header row with "Professor" and "Department" columns (any order).
          Optional "User ID Override" / "Sub Account ID Override" columns.
        </p>
      </div>

      <div className={styles.field}>
        <span className={styles.label}>Professor column is a</span>
        <div className={styles.radioRow}>
          <label>
            <input type="radio" checked={professorMode === 'search'} onChange={() => setProfessorMode('search')} disabled={disabled} />
            Search term
          </label>
          <label>
            <input type="radio" checked={professorMode === 'id'} onChange={() => setProfessorMode('id')} disabled={disabled} />
            Canvas user ID
          </label>
        </div>
      </div>

      <div className={styles.field}>
        <span className={styles.label}>Department column is a</span>
        <div className={styles.radioRow}>
          <label>
            <input type="radio" checked={departmentMode === 'search'} onChange={() => setDepartmentMode('search')} disabled={disabled} />
            Department name
          </label>
          <label>
            <input type="radio" checked={departmentMode === 'id'} onChange={() => setDepartmentMode('id')} disabled={disabled} />
            Sub-account ID
          </label>
        </div>
      </div>

      <label className={styles.checkboxRow}>
        <input type="checkbox" checked={dryRun} onChange={e => setDryRun(e.target.checked)} disabled={disabled} />
        <span>
          Dry run
          <span className={styles.checkboxHint}> — resolves every row without creating any courses. Ambiguous rows are never resolved automatically; they're reported as "needs review".</span>
        </span>
      </label>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : dryRun ? 'Preview (dry run)' : 'Run batch'}
        </button>
        {running && (
          <button className={styles.abort} type="button" onClick={onAbort}>Abort</button>
        )}
      </div>
    </form>
  )
}

/** Tab strip plus whichever of the two forms is active. */
export default function PortfolioProvisioningForm({
  tab, onTabChange,
  singleProps, batchProps,
}) {
  return (
    <div>
      <div className={styles.tabs}>
        <button
          type="button"
          className={`${styles.tab} ${tab === 'single' ? styles.tabActive : ''}`}
          onClick={() => onTabChange('single')}
        >
          Single hire
        </button>
        <button
          type="button"
          className={`${styles.tab} ${tab === 'batch' ? styles.tabActive : ''}`}
          onClick={() => onTabChange('batch')}
        >
          Batch
        </button>
      </div>
      {tab === 'single' ? <SingleHireForm {...singleProps} /> : <BatchForm {...batchProps} />}
    </div>
  )
}
