import { useState, useEffect } from 'react'
import styles from './DeleteInactiveForm.module.css'

const API_BASE = '/api/delete_inactive'

/**
 * Run-configuration form: term dropdown (loaded from /terms), concurrency,
 * optional cutoff, and the dry-run checkbox. Unticking dry run reveals a
 * warning box and requires typing DELETE before the form will submit.
 */
export default function DeleteInactiveForm({ onSubmit, onAbort, disabled, running }) {
  const [terms, setTerms] = useState([])
  const [termsError, setTermsError] = useState('')
  const [termKey, setTermKey] = useState('')
  const [dryRun, setDryRun] = useState(true)
  const [concurrency, setConcurrency] = useState(20)
  const [confirmText, setConfirmText] = useState('')
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [cutoff, setCutoff] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/terms`)
      .then(r => {
        if (!r.ok) throw new Error('Could not load terms')
        return r.json()
      })
      .then(setTerms)
      .catch(() => setTermsError('Could not load the term list.'))
  }, [])

  /** Checks the inputs (including the DELETE confirmation) and hands a payload to onSubmit. */
  function handleSubmit(e) {
    e.preventDefault()

    if (!termKey) {
      setError('Select a term.')
      return
    }
    if (concurrency < 1 || concurrency > 50) {
      setError('Concurrency must be between 1 and 50.')
      return
    }
    if (!dryRun && confirmText.trim().toUpperCase() !== 'DELETE') {
      setError('Type DELETE in the confirmation box to run a real deletion.')
      return
    }
    setError('')

    const payload = { term_key: termKey, dry_run: dryRun, concurrency: Number(concurrency) }
    if (cutoff.trim()) payload.cutoff = cutoff.trim()

    onSubmit(payload, setError)
  }

  const selectedTerm = terms.find(t => t.key === termKey)

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_key">Term</label>
        <select
          id="term_key"
          className={styles.input}
          value={termKey}
          onChange={e => setTermKey(e.target.value)}
          disabled={disabled || (terms.length === 0 && !termsError)}
        >
          <option value="">
            {termsError ? 'Term list unavailable' : terms.length === 0 ? 'Loading terms…' : 'Select a term…'}
          </option>
          {terms.map(t => (
            <option key={t.key} value={t.key}>{t.label}</option>
          ))}
        </select>
        {termsError && <p className={styles.hint}>{termsError}</p>}
        {selectedTerm?.include_orgs && (
          <p className={styles.hint}>This term also sweeps student org courses (sub-account 204).</p>
        )}
      </div>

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

      <div className={styles.field}>
        <button
          type="button"
          className={styles.advancedToggle}
          onClick={() => setShowAdvanced(v => !v)}
          disabled={disabled}
        >
          {showAdvanced ? 'Hide advanced options' : 'Advanced options'}
        </button>
        {showAdvanced && (
          <label className={styles.field}>
            <span className={styles.label}>Cutoff (optional — "late" catch-up run)</span>
            <input
              className={styles.input}
              type="text"
              placeholder="e.g. 2026-05-12 or 2026-05-12T17:00:00-04:00"
              value={cutoff}
              onChange={e => setCutoff(e.target.value)}
              disabled={disabled}
              autoComplete="off"
            />
            <p className={styles.hint}>
              When set, only inactive enrollments whose Canvas updated_at is
              before this cutoff are targeted — narrower than an ordinary
              run, for catching up on enrollments that went inactive a while
              ago. Bare dates/times with no UTC offset are treated as
              America/New_York. Leave blank for an ordinary run.
            </p>
          </label>
        )}
      </div>

      <label className={styles.checkboxRow}>
        <input
          type="checkbox"
          checked={dryRun}
          onChange={e => { setDryRun(e.target.checked); setConfirmText('') }}
          disabled={disabled}
        />
        <span>
          Dry run
          <span className={styles.checkboxHint}>
            {' '}— fetches, filters, and writes a rollback-CSV preview without
            deleting anything. Always run this first.
          </span>
        </span>
      </label>

      {!dryRun && (
        <div className={styles.dangerBox}>
          <p className={styles.dangerTitle}>This permanently deletes Canvas enrollments.</p>
          <p className={styles.dangerBody}>
            Every deletion is recoverable only via the rollback CSV's SIS
            re-import — there is no other undo. The Canvas environment this
            run targets (live/beta/test) is fixed for the whole dashboard by
            <code className={styles.code}>CANVAS_ENV</code>, not chosen here.
            Run a dry run first and review its rollback CSV before doing this.
          </p>
          <label className={styles.field}>
            <span className={styles.label}>Type DELETE to confirm</span>
            <input
              className={styles.input}
              type="text"
              value={confirmText}
              onChange={e => setConfirmText(e.target.value)}
              disabled={disabled}
              autoComplete="off"
            />
          </label>
        </div>
      )}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={dryRun ? styles.submit : styles.submitDanger} type="submit" disabled={disabled}>
          {running ? 'Running…' : dryRun ? 'Preview (dry run)' : 'Delete inactive enrollments'}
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
