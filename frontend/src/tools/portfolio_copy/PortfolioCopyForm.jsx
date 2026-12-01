import { useState, useEffect } from 'react'
import styles from './PortfolioCopyForm.module.css'

const ENVS = [
  { value: 'live', label: 'Live' },
  { value: 'beta', label: 'Beta', requiresKey: 'betaConfigured' },
  { value: 'test', label: 'Test', requiresKey: 'testConfigured' },
]

/**
 * Run-configuration form: profile picker, faculty emails (search-mode
 * profiles only), target account, environment and the dry-run checkbox.
 * Unticking dry run reveals a warning and requires typing COPY before the
 * form will submit a run that creates courses in Canvas.
 */
export default function PortfolioCopyForm({
  profiles, betaConfigured, testConfigured,
  onSubmit, onAbort, disabled, running,
}) {
  const [profile, setProfile] = useState('')
  const [dryRun, setDryRun] = useState(true)
  const [env, setEnv] = useState('live')
  const [emailsText, setEmailsText] = useState('')
  const [destAccount, setDestAccount] = useState('')
  const [confirmText, setConfirmText] = useState('')
  const [error, setError] = useState('')

  const activeProfile = profiles.find(p => p.key === profile) || profiles[0]
  const isSearchMode = activeProfile?.source_mode === 'search'
  const emails = emailsText.split('\n').map(l => l.trim()).filter(Boolean)

  // Pre-fill the target account with the selected profile's default.
  useEffect(() => {
    if (activeProfile) setDestAccount(String(activeProfile.dest_sub_account_id ?? ''))
  }, [activeProfile?.key])

  /** Checks the inputs (including the COPY confirmation for real runs) and hands a payload to onSubmit. */
  function handleSubmit(e) {
    e.preventDefault()
    const key = profile || profiles[0]?.key
    if (!key) {
      setError('No profiles are available.')
      return
    }
    if (isSearchMode && emails.length === 0) {
      setError('Enter at least one faculty email address.')
      return
    }
    const destAccountId = Number(destAccount.trim())
    if (!destAccount.trim() || !Number.isInteger(destAccountId) || destAccountId <= 0) {
      setError('Target account ID must be a positive whole number.')
      return
    }
    if (!dryRun && confirmText.trim().toUpperCase() !== 'COPY') {
      setError('Type COPY in the confirmation box to create courses in Canvas.')
      return
    }
    setError('')
    onSubmit({
      profile: key,
      dry_run: dryRun,
      env,
      emails: isSearchMode ? emails : null,
      dest_account_id: destAccountId,
    }, setError)
  }

  const configured = { betaConfigured, testConfigured }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <span className={styles.label}>Profile</span>
        <div className={styles.pillRow}>
          {profiles.map(p => (
            <button
              key={p.key}
              type="button"
              className={`${styles.pill} ${(profile || profiles[0]?.key) === p.key ? styles.pillActive : ''}`}
              onClick={() => setProfile(p.key)}
              disabled={disabled}
            >
              {p.label}
            </button>
          ))}
        </div>
        <p className={styles.hint}>
          {isSearchMode
            ? 'Looks up each faculty member’s Canvas portfolio by email and copies it with a "-R" course code suffix.'
            : 'Copies every portfolio course in the configured department sub-accounts with an "FA-" course code prefix.'}
        </p>
      </div>

      {isSearchMode && (
        <div className={styles.field}>
          <label className={styles.label} htmlFor="emails">
            Faculty emails{' '}
            <span className={styles.labelHint}>
              (one per line{emails.length > 0 ? ` · ${emails.length} entered` : ''})
            </span>
          </label>
          <textarea
            id="emails"
            className={styles.textarea}
            rows={5}
            value={emailsText}
            onChange={e => setEmailsText(e.target.value)}
            disabled={disabled}
            placeholder={'jsmith@yourschool.edu\najones@yourschool.edu'}
          />
        </div>
      )}

      <div className={styles.field}>
        <label className={styles.label} htmlFor="dest_account_id">Target account ID</label>
        <input
          id="dest_account_id"
          className={styles.input}
          type="number"
          min="1"
          placeholder="e.g. 1"
          value={destAccount}
          onChange={e => setDestAccount(e.target.value)}
          disabled={disabled}
        />
        <p className={styles.hint}>
          The Canvas sub-account the copies are created in
          {activeProfile ? ` (default for ${activeProfile.label}: ${activeProfile.dest_sub_account_id})` : ''}.
          Do a dry run first after changing it.
        </p>
      </div>

      <div className={styles.field}>
        <span className={styles.label}>Environment</span>
        <div className={styles.pillRow}>
          {ENVS.map(({ value, label, requiresKey }) => {
            const available = !requiresKey || configured[requiresKey]
            return (
              <button
                key={value}
                type="button"
                className={`${styles.pill} ${env === value ? styles.pillActive : ''}`}
                onClick={() => available && setEnv(value)}
                disabled={disabled || !available}
                title={!available ? 'Not configured' : undefined}
              >
                {label}
              </button>
            )
          })}
        </div>
      </div>

      <label className={styles.checkboxRow}>
        <input
          type="checkbox"
          checked={dryRun}
          onChange={e => setDryRun(e.target.checked)}
          disabled={disabled}
        />
        <span>
          Dry run
          <span className={styles.checkboxHint}> — plans copies but makes no changes in Canvas.</span>
        </span>
      </label>

      {!dryRun && (
        <div className={styles.dangerBox}>
          <p className={styles.dangerTitle}>This creates new courses in Canvas ({env}).</p>
          <p className={styles.dangerBody}>
            Every portfolio found gets a new course in account {destAccount || '—'} and a
            full content copy. Running it twice makes duplicate courses, and cancelling
            does not remove copies already made. Do a dry run first.
          </p>
          <label className={styles.field}>
            <span className={styles.label}>Type COPY to confirm</span>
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
          {running ? 'Running…' : dryRun ? 'Preview (dry run)' : 'Run copy'}
        </button>
        {running && (
          <button className={styles.abort} type="button" onClick={onAbort}>Abort</button>
        )}
      </div>
    </form>
  )
}
