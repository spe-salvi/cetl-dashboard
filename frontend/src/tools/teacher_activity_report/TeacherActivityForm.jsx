import { useState, useEffect } from 'react'
import styles from './TeacherActivityForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/teacher_activity_report'

/**
 * Report settings form: term (required), optional account ID, and
 * advanced overrides. Warns up front when the automatic Canvas login
 * isn't configured, and shows Abort while a run is going.
 */
export default function TeacherActivityForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termId, setTermId] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  // null until /config answers, so the warning doesn't flash on load.
  const [autoLogin, setAutoLogin] = useState(null)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`)
        return r.json()
      })
      .then(cfg => setAutoLogin(!!cfg.auto_login_available))
      .catch(() => {})
  }, [])

  /** Check the term ID, build the request body from the filled-in fields, and hand it to onSubmit. */
  function handleSubmit(e) {
    e.preventDefault()

    if (!termId) {
      setError('Select a term.')
      return
    }
    if (!/^\d+$/.test(termId)) {
      setError('Term ID must be a whole number.')
      return
    }
    setError('')

    const payload = { term_id: Number(termId) }
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (searchTerm.trim()) payload.search_term = searchTerm.trim()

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
        <label className={styles.label} htmlFor="term_id">Term</label>
        <TermPicker
          id="term_id"
          className={styles.input}
          value={termId}
          onChange={setTermId}
          accountId={accountId}
          disabled={disabled}
        />
      </div>

      <p className={styles.hint}>
        Canvas has no API for this report — it's scraped from the teacher-activity page.
        The tool logs in to Canvas itself (including MFA) at the start of each run.
      </p>

      {autoLogin === false && (
        <p className={styles.error}>
          Automatic Canvas login isn't configured — set CANVAS_BACKDOOR_URL,
          CANVAS_ADMIN_USERNAME, CANVAS_ADMIN_PASSWORD and CANVAS_ADMIN_TOTP_SECRET in .env.
        </p>
      )}

      <button
        type="button"
        className={styles.advancedToggle}
        onClick={() => setShowAdvanced(v => !v)}
        disabled={disabled}
      >
        {showAdvanced ? 'Hide advanced options' : 'Show advanced options'}
      </button>

      {showAdvanced && (
        <>
          <div className={styles.field}>
            <label className={styles.label} htmlFor="search_term">Online-section marker</label>
            <input
              id="search_term"
              className={styles.input}
              type="text"
              placeholder="Defaults to -OL-"
              value={searchTerm}
              onChange={e => setSearchTerm(e.target.value)}
              disabled={disabled}
              autoComplete="off"
            />
          </div>
        </>
      )}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : 'Build report'}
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
