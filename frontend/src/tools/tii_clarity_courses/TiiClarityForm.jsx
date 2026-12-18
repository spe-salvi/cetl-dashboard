/**
 * Scan settings form: account and term list. Scans always run against live
 * Canvas. Loads the server's default terms from /config.
 */
import { useState, useEffect } from 'react'
import styles from './TiiClarityForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/tii_clarity_courses'
const POSITIVE_INT = /^[1-9]\d*$/

/** The scan form; validates input locally and hands a request body to `onSubmit`. */
export default function TiiClarityForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termParts, setTermParts] = useState([])
  const [defaultTerms, setDefaultTerms] = useState([])
  const [error, setError] = useState('')

  /** On mount, load the default term count; a failure keeps the form usable. */
  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(cfg => setDefaultTerms(cfg.default_terms || []))
      .catch(() => {})
  }, [])

  /** Validate the fields and build the request body; problems are shown under the form. */
  function handleSubmit(e) {
    e.preventDefault()

    if (accountId.trim() && !POSITIVE_INT.test(accountId.trim())) {
      setError('Account ID must be a positive whole number.')
      return
    }
    const badTerm = termParts.find(t => !POSITIVE_INT.test(t))
    if (badTerm) {
      setError(`"${badTerm}" is not a term ID. Use whole numbers separated by commas.`)
      return
    }
    setError('')

    const payload = {}
    if (accountId.trim()) payload.account_id = Number(accountId.trim())

    const terms = termParts.map(Number)
    if (terms.length > 0) payload.terms = terms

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
        <label className={styles.label} htmlFor="terms">Terms to scan</label>
        <TermPicker
          id="terms"
          className={styles.input}
          multiple
          value={termParts}
          onChange={setTermParts}
          accountId={accountId}
          disabled={disabled}
        />
        <p className={styles.hint}>
          Add as many terms as you need. Leave empty to scan all
          {defaultTerms.length > 0 ? ` ${defaultTerms.length}` : ''} configured terms.
          Every course in every listed term is scanned for Turnitin Clarity assignments
          &mdash; this can take a while for a full sweep.
        </p>
      </div>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Scanning…' : 'Scan for Clarity assignments'}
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
