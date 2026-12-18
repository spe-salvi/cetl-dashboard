import { useState } from 'react'
import styles from './UsersForm.module.css'

/**
 * Sidebar form for the report: optional account id, and the Logins-verification
 * toggle. Validates locally, then hands the payload to onSubmit.
 */
export default function UsersForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [verifyLogins, setVerifyLogins] = useState(true)
  const [error, setError] = useState('')

  /** Check the inputs, build the POST body, and pass along setError so server 422s show here too. */
  function handleSubmit(e) {
    e.preventDefault()
    const trimmedAccount = accountId.trim()
    if (trimmedAccount && !/^[1-9]\d*$/.test(trimmedAccount)) {
      setError('Account ID must be a positive whole number.')
      return
    }
    setError('')

    const payload = { verify_logins: verifyLogins }
    if (trimmedAccount) payload.account_id = Number(trimmedAccount)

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

      <label className={styles.checkboxRow}>
        <input
          type="checkbox"
          checked={verifyLogins}
          onChange={e => setVerifyLogins(e.target.checked)}
          disabled={disabled}
        />
        <span>
          Verify against Logins API
          <span className={styles.checkboxHint}>
            {' '}— catches an SIS ID on a secondary login the account list misses. Slower, more thorough.
          </span>
        </span>
      </label>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : 'Run report'}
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
