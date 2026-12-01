/**
 * Scan settings form: account, live/beta instance, term list and concurrency.
 * Loads the server's default terms and beta availability from /config.
 */
import { useState, useEffect } from 'react'
import styles from './TiiClarityForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/tii_clarity_courses'
const POSITIVE_INT = /^[1-9]\d*$/

/** The scan form; validates input locally and hands a request body to `onSubmit`. */
export default function TiiClarityForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [env, setEnv] = useState('live')
  const [termParts, setTermParts] = useState([])
  const [defaultTerms, setDefaultTerms] = useState([])
  const [betaConfigured, setBetaConfigured] = useState(true)
  const [concurrency, setConcurrency] = useState('')
  const [error, setError] = useState('')

  /** On mount, load the default term count and whether beta is usable; failures keep the defaults. */
  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(cfg => {
        setDefaultTerms(cfg.default_terms || [])
        setBetaConfigured(!!cfg.beta_configured)
      })
      .catch(() => {})
  }, [])

  /** Validate the fields and build the request body; problems are shown under the form. */
  function handleSubmit(e) {
    e.preventDefault()

    if (env === 'beta' && !betaConfigured) {
      setError('Beta Canvas isn’t configured (CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA).')
      return
    }
    if (concurrency && !(Number.isInteger(Number(concurrency)) && concurrency >= 1 && concurrency <= 50)) {
      setError('Concurrency must be a whole number between 1 and 50.')
      return
    }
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

    const payload = { env }
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (concurrency) payload.concurrency = Number(concurrency)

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

      <div className={styles.field}>
        <label className={styles.label} htmlFor="concurrency">Concurrency</label>
        <input
          id="concurrency"
          className={styles.input}
          type="number"
          min={1}
          max={50}
          placeholder="Defaults to 20"
          value={concurrency}
          onChange={e => setConcurrency(e.target.value)}
          disabled={disabled}
        />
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
