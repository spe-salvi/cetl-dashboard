/**
 * Run form for the ReadyGo Feed page: term and an optional course search
 * term. The server picks the segment profile from the term's name (Summer
 * terms get the summer segments). Runs always use live Canvas. Defaults
 * come from GET /api/readygo_feed/config.
 */
import { useState, useEffect } from 'react'
import styles from './ReadyGoForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/readygo_feed'

/**
 * Renders the run form and builds the POST payload, leaving out blank
 * fields so the server falls back to its configured defaults.
 */
export default function ReadyGoForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termId, setTermId] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [defaultTerm, setDefaultTerm] = useState(null)
  const [defaultSearchTerm, setDefaultSearchTerm] = useState('-OL-')
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => {
        if (!r.ok) throw new Error(`config HTTP ${r.status}`)
        return r.json()
      })
      .then(cfg => {
        setDefaultTerm(cfg.default_term ?? null)
        setDefaultSearchTerm(cfg.default_search_term || '-OL-')
      })
      .catch(() => {})
  }, [])

  /** Validates the inputs and hands the payload to the page's onSubmit. */
  function handleSubmit(e) {
    e.preventDefault()

    if (!termId && !defaultTerm) {
      setError('Select a term (no default term is configured).')
      return
    }
    if (termId && !/^\d+$/.test(termId)) {
      setError('Term ID must be a whole number.')
      return
    }
    setError('')

    const payload = {}
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (termId) payload.term_id = Number(termId)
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
          emptyOption={defaultTerm ? 'Configured default term' : null}
          disabled={disabled}
        />
      </div>

      <details className={styles.advanced}>
        <summary className={styles.advancedSummary}>Advanced options</summary>
        <div className={styles.field}>
          <label className={styles.label} htmlFor="search_term">Course search term</label>
          <input
            id="search_term"
            className={styles.input}
            type="text"
            placeholder={`Defaults to "${defaultSearchTerm}"`}
            value={searchTerm}
            onChange={e => setSearchTerm(e.target.value)}
            disabled={disabled}
            autoComplete="off"
          />
        </div>
      </details>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Building feed…' : 'Build ReadyGo feed'}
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
