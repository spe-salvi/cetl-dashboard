import { useState, useEffect } from 'react'
import styles from './GradebookExportForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * Gradebook export form: optional term, archive password (entered twice),
 * and stop-on-error. Also asks /config whether automatic Canvas login is set
 * up and warns if not.
 */

const API_BASE = '/api/gradebook_export'

/** The run form; validates locally, then calls onSubmit(payload, setError) so the server's 422 can show here too. */
export default function GradebookExportForm({ onSubmit, onAbort, disabled, running }) {
  const [termId, setTermId] = useState('')
  const [stopOnError, setStopOnError] = useState(false)
  const [archivePassword, setArchivePassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  // null until /config answers, so the warning doesn't flash on load.
  const [autoLogin, setAutoLogin] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => r.json())
      .then(cfg => setAutoLogin(!!cfg.auto_login_available))
      .catch(() => {})
  }, [])

  /** Checks the passwords match and the term id is a positive integer, then builds the POST body. */
  function handleSubmit(e) {
    e.preventDefault()
    setError('')

    if (!archivePassword) {
      setError('Enter a password for the archive.')
      return
    }
    if (archivePassword !== confirmPassword) {
      setError("The archive passwords don't match.")
      return
    }

    const payload = { stop_on_error: stopOnError, archive_password: archivePassword }
    if (termId) {
      const parsed = Number(termId)
      if (!Number.isInteger(parsed) || parsed <= 0) {
        setError('Term ID must be a positive whole number.')
        return
      }
      payload.term_id = parsed
    }

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_id">Term</label>
        <TermPicker
          id="term_id"
          className={styles.input}
          value={termId}
          onChange={setTermId}
          emptyOption="All terms"
          disabled={disabled}
        />
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="archive_password">Archive Password</label>
        <input
          id="archive_password"
          className={styles.input}
          type="password"
          placeholder="Encrypts the downloaded ZIP"
          value={archivePassword}
          onChange={e => setArchivePassword(e.target.value)}
          disabled={disabled}
          autoComplete="new-password"
        />
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="confirm_password">Confirm Password</label>
        <input
          id="confirm_password"
          className={styles.input}
          type="password"
          value={confirmPassword}
          onChange={e => setConfirmPassword(e.target.value)}
          disabled={disabled}
          autoComplete="new-password"
        />
        <p className={styles.hint}>
          You'll need this password to open the archive. It isn't saved anywhere, so keep a copy.
        </p>
      </div>

      <label className={styles.checkboxField}>
        <input
          type="checkbox"
          checked={stopOnError}
          onChange={e => setStopOnError(e.target.checked)}
          disabled={disabled}
        />
        <span>Stop on first course failure</span>
      </label>

      <p className={styles.hint}>
        Exports every course's gradebook as a CSV and packages them into one AES-256
        encrypted ZIP archive. The tool logs in to Canvas itself (including MFA) at the
        start of each run.
      </p>

      {autoLogin === false && (
        <p className={styles.error}>
          Automatic Canvas login isn't configured — set CANVAS_BACKDOOR_URL,
          CANVAS_ADMIN_USERNAME, CANVAS_ADMIN_PASSWORD and CANVAS_ADMIN_TOTP_SECRET in .env.
        </p>
      )}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : '▶ Export Gradebooks'}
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
