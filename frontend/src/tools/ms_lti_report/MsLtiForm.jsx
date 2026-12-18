/** Scan settings form for the MS LTI Report: account and term. Scans always run on live Canvas. */
import { useState } from 'react'
import styles from './MsLtiForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * Collects and checks the scan inputs, then hands a JSON payload to onSubmit.
 */
export default function MsLtiForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termId, setTermId] = useState('')
  const [error, setError] = useState('')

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
    setError('')

    const payload = { term_id: Number(termId) }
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
