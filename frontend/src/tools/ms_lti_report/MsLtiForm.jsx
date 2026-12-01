/** Scan settings form for the MS LTI Report: account, term, live/beta Canvas, and concurrency. */
import { useState, useEffect } from 'react'
import styles from './MsLtiForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/ms_lti_report'

/**
 * Collects and checks the scan inputs, then hands a JSON payload to onSubmit.
 * On mount it asks /config whether beta Canvas is set up and disables the
 * Beta option when it isn't.
 */
export default function MsLtiForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [env, setEnv] = useState('live')
  const [termId, setTermId] = useState('')
  const [betaConfigured, setBetaConfigured] = useState(true)
  const [concurrency, setConcurrency] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`${API_BASE}/config`)
      .then(r => r.json())
      .then(cfg => setBetaConfigured(!!cfg.beta_configured))
      .catch(() => {})
  }, [])

  /** Validate the inputs, show the first problem found, or submit the payload. */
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
    if (accountId.trim() && !/^\d+$/.test(accountId.trim())) {
      setError('Account ID must be a number.')
      return
    }
    if (env === 'beta' && !betaConfigured) {
      setError('Beta Canvas isn’t configured (CANVAS_BASE_URL_BETA/CANVAS_TOKEN_BETA).')
      return
    }
    if (concurrency && (concurrency < 1 || concurrency > 100)) {
      setError('Concurrency must be between 1 and 100.')
      return
    }
    setError('')

    const payload = { term_id: Number(termId), env }
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (concurrency) payload.concurrency = Number(concurrency)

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
        <label className={styles.label} htmlFor="concurrency">Concurrency</label>
        <input
          id="concurrency"
          className={styles.input}
          type="number"
          min={1}
          max={100}
          placeholder="Defaults to 20"
          value={concurrency}
          onChange={e => setConcurrency(e.target.value)}
          disabled={disabled}
        />
      </div>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Scanning…' : 'Scan for MS LTI usage'}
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
