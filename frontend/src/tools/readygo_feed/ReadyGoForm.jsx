/**
 * Run form for the ReadyGo Feed page: term, semester type, live/beta
 * instance and an optional course search term. Defaults come from
 * GET /api/readygo_feed/config.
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
  const [env, setEnv] = useState('live')
  const [termId, setTermId] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [semesterType, setSemesterType] = useState('')
  const [betaConfigured, setBetaConfigured] = useState(true)
  const [defaultTerm, setDefaultTerm] = useState(null)
  const [defaultSearchTerm, setDefaultSearchTerm] = useState('-OL-')
  const [defaultSemesterType, setDefaultSemesterType] = useState('fa-sp')
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => {
        if (!r.ok) throw new Error(`config HTTP ${r.status}`)
        return r.json()
      })
      .then(cfg => {
        setBetaConfigured(!!cfg.beta_configured)
        setDefaultTerm(cfg.default_term ?? null)
        setDefaultSearchTerm(cfg.default_search_term || '-OL-')
        setDefaultSemesterType(cfg.default_semester_type || 'fa-sp')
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
    if (env === 'beta' && !betaConfigured) {
      setError('Beta Canvas isn’t configured (CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA).')
      return
    }
    setError('')

    const payload = { env }
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (termId) payload.term_id = Number(termId)
    if (searchTerm.trim()) payload.search_term = searchTerm.trim()
    if (semesterType) payload.semester_type = semesterType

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

      <div className={styles.field}>
        <label className={styles.label} htmlFor="semester_type">Semester type</label>
        <select
          id="semester_type"
          className={styles.input}
          value={semesterType}
          onChange={e => setSemesterType(e.target.value)}
          disabled={disabled}
        >
          <option value="">Default ({defaultSemesterType})</option>
          <option value="fa-sp">Fall/Spring (3 segments)</option>
          <option value="summer">Summer (5 segments)</option>
        </select>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="env">Canvas instance</label>
        <select
          id="env"
          className={styles.input}
          value={env}
          onChange={e => setEnv(e.target.value)}
          disabled={disabled}
        >
          <option value="live">Live</option>
          <option value="beta" disabled={!betaConfigured}>
            Beta{betaConfigured ? '' : ' (not configured)'}
          </option>
        </select>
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
