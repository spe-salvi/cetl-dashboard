import { useState } from 'react'
import styles from './PublishForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * The form where staff pick a term, action and options, then start a run. Dry run starts
 * checked so a first click never changes Canvas. Calls `onSubmit(payload, setError)` when valid.
 */
export default function PublishForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termId, setTermId] = useState('')
  const [termName, setTermName] = useState('')
  const [useTermName, setUseTermName] = useState(false)
  const [action, setAction] = useState('publish')
  const [modality, setModality] = useState('all')
  const [dryRun, setDryRun] = useState(true)
  const [concurrency, setConcurrency] = useState(20)
  const [error, setError] = useState('')

  /** Checks the inputs, builds the request body, and hands it to onSubmit (or shows an error). */
  function handleSubmit(e) {
    e.preventDefault()

    if (!useTermName && !termId) {
      setError('Select a term, or switch to entering a term name.')
      return
    }
    if (useTermName && !termName.trim()) {
      setError('Enter a term name.')
      return
    }
    if (!useTermName && !/^\d+$/.test(termId)) {
      setError('Term ID must be a whole number.')
      return
    }
    if (concurrency < 1 || concurrency > 50) {
      setError('Concurrency must be between 1 and 50.')
      return
    }
    setError('')

    const payload = { action, modality, dry_run: dryRun, concurrency: Number(concurrency) }
    if (useTermName) payload.term_name = termName.trim()
    else payload.term_id = Number(termId)
    if (accountId.trim()) payload.account_id = Number(accountId.trim())

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="account_id">Account ID</label>
        <input
          id="account_id"
          className={styles.input}
          type="text"
          placeholder="e.g. 1"
          value={accountId}
          onChange={e => setAccountId(e.target.value)}
          disabled={disabled}
          autoComplete="off"
        />
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="term">Term</label>
        {!useTermName ? (
          <TermPicker
            id="term"
            className={styles.input}
            value={termId}
            onChange={setTermId}
            accountId={accountId}
            disabled={disabled}
          />
        ) : (
          <input
            id="term"
            className={styles.input}
            type="text"
            placeholder="Exact term name, e.g. Fall 2026"
            value={termName}
            onChange={e => setTermName(e.target.value)}
            disabled={disabled}
            autoComplete="off"
          />
        )}
        <button
          type="button"
          className={styles.advancedToggle}
          onClick={() => setUseTermName(v => !v)}
          disabled={disabled}
        >
          {useTermName ? 'Pick from the term list instead' : "Don't see it? Enter the term name"}
        </button>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="action">Action</label>
        <select
          id="action"
          className={styles.input}
          value={action}
          onChange={e => setAction(e.target.value)}
          disabled={disabled}
        >
          <option value="publish">Publish</option>
          <option value="unpublish">Unpublish</option>
        </select>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="modality">Modality</label>
        <select
          id="modality"
          className={styles.input}
          value={modality}
          onChange={e => setModality(e.target.value)}
          disabled={disabled}
        >
          <option value="all">All sections</option>
          <option value="online">Online only</option>
          <option value="onground">On-ground only</option>
        </select>
      </div>

      <label className={styles.checkboxRow}>
        <input
          type="checkbox"
          checked={dryRun}
          onChange={e => setDryRun(e.target.checked)}
          disabled={disabled}
        />
        <span>
          Dry run
          <span className={styles.checkboxHint}>
            {' '}— preview what would happen; no course is actually changed. The
            preview is downloadable, same as a real run.
          </span>
        </span>
      </label>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="concurrency">Concurrency</label>
        <input
          id="concurrency"
          className={styles.input}
          type="number"
          min={1}
          max={50}
          value={concurrency}
          onChange={e => setConcurrency(e.target.value)}
          disabled={disabled}
        />
      </div>

      {!dryRun && (
        <div className={styles.warnBox}>
          {action === 'publish'
            ? 'This will make matching courses visible to students. Empty courses (no students, no teacher) are skipped automatically.'
            : "This will unpublish matching courses. Canvas rejects unpublishing any course that already has student submissions — those are reported as failed, not silently skipped."}
        </div>
      )}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : dryRun ? 'Preview' : `${action === 'publish' ? 'Publish' : 'Unpublish'} courses`}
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
