import { useState, useEffect } from 'react'
import styles from './PortfolioCopyForm.module.css'

/**
 * Run-configuration form: profile picker, faculty emails (search-mode
 * profiles only), target account and the dry-run checkbox. Runs always
 * target live Canvas.
 * Unticking dry run reveals a warning and requires typing COPY before the
 * form will submit a run that creates courses in Canvas.
 */
export default function PortfolioCopyForm({
  profiles,
  onSubmit, onAbort, disabled, running,
}) {
  const [profile, setProfile] = useState('')
  const [dryRun, setDryRun] = useState(true)
  const [emailsText, setEmailsText] = useState('')
  const [destAccount, setDestAccount] = useState('')
  const [customPrefix, setCustomPrefix] = useState(false)
  const [codePrefix, setCodePrefix] = useState('')
  const [overwrite, setOverwrite] = useState(false)
  const [confirmText, setConfirmText] = useState('')
  const [error, setError] = useState('')

  const activeProfile = profiles.find(p => p.key === profile) || profiles[0]
  const isSearchMode = activeProfile?.source_mode === 'search'
  const defaultPrefix = activeProfile?.default_code_prefix || null
  const codeSuffix = activeProfile?.code_suffix || ''
  const canOverwrite = Boolean(activeProfile?.supports_overwrite)
  const sendOverwrite = canOverwrite && overwrite
  // A real overwrite run deletes courses, so it takes a different word.
  const confirmWord = sendOverwrite ? 'OVERWRITE' : 'COPY'
  const emails = emailsText.split('\n').map(l => l.trim()).filter(Boolean)
  const effectivePrefix = customPrefix ? codePrefix.trim() : defaultPrefix

  // Pre-fill the target account and code prefix with the selected profile's
  // defaults; switching profile turns the custom prefix and overwrite off again.
  useEffect(() => {
    if (activeProfile) setDestAccount(String(activeProfile.dest_sub_account_id ?? ''))
    setCustomPrefix(false)
    setCodePrefix(activeProfile?.default_code_prefix || '')
    setOverwrite(false)
  }, [activeProfile?.key])

  // The COPY/OVERWRITE confirmation is for one run with one set of choices:
  // changing any of them (profile, overwrite, dry run, target account)
  // empties it, so it has to be typed again.
  useEffect(() => {
    setConfirmText('')
  }, [activeProfile?.key, overwrite, dryRun, destAccount])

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
    const sendPrefix = Boolean(defaultPrefix) && customPrefix
    if (sendPrefix && !/^[A-Za-z0-9_.-]{1,20}$/.test(codePrefix.trim())) {
      setError('Course code prefix must be 1–20 letters, digits, "-", "_" or ".".')
      return
    }
    if (!dryRun && confirmText.trim().toUpperCase() !== confirmWord) {
      setError(sendOverwrite
        ? 'Type OVERWRITE in the confirmation box to create courses and delete the old copies in Canvas.'
        : 'Type COPY in the confirmation box to create courses in Canvas.')
      return
    }
    setError('')
    const payload = {
      profile: key,
      dry_run: dryRun,
      emails: isSearchMode ? emails : null,
      dest_account_id: destAccountId,
    }
    if (sendPrefix) payload.code_prefix = codePrefix.trim()
    if (sendOverwrite) payload.overwrite = true
    // Every real run needs the word typed again, even with the same settings.
    if (!dryRun) setConfirmText('')
    onSubmit(payload, setError)
  }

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
            ? `Looks up each faculty member’s Canvas portfolio by email and copies it with a "${effectivePrefix || 'P-'}" course code prefix and a "${codeSuffix || '-R'}" suffix.`
            : `Copies every portfolio course in the configured department sub-accounts with a "${effectivePrefix || 'P-'}" course code prefix.`}
        </p>
      </div>

      {defaultPrefix && (
        <div className={styles.field}>
          <label className={styles.checkboxRow}>
            <input
              type="checkbox"
              checked={customPrefix}
              onChange={e => setCustomPrefix(e.target.checked)}
              disabled={disabled}
            />
            <span>
              Custom course code prefix
              <span className={styles.checkboxHint}> — default is "{defaultPrefix}".</span>
            </span>
          </label>
          {customPrefix && (
            <>
              <label className={styles.label} htmlFor="code_prefix">Course code prefix</label>
              <input
                id="code_prefix"
                className={styles.input}
                type="text"
                maxLength={20}
                placeholder={defaultPrefix}
                value={codePrefix}
                onChange={e => setCodePrefix(e.target.value)}
                disabled={disabled}
                autoComplete="off"
              />
              <p className={styles.hint}>
                Replaces the leading "P-" of each source code: P-SMITH-PORT becomes{' '}
                {(codePrefix.trim() || defaultPrefix)}SMITH-PORT{codeSuffix}. Include any trailing "-" yourself.
              </p>
            </>
          )}
        </div>
      )}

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

      {canOverwrite && (
        <label className={styles.checkboxRow}>
          <input
            type="checkbox"
            checked={overwrite}
            onChange={e => setOverwrite(e.target.checked)}
            disabled={disabled}
          />
          <span>
            Overwrite
            <span className={styles.checkboxHint}>
              {' '}— after each new copy succeeds, deletes the courses already in account{' '}
              {destAccount || '—'} with the same course code. Other courses are left alone.
            </span>
          </span>
        </label>
      )}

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
          <p className={styles.dangerTitle}>
            {sendOverwrite
              ? 'This creates new courses and DELETES old ones in live Canvas.'
              : 'This creates new courses in live Canvas.'}
          </p>
          <p className={styles.dangerBody}>
            Every portfolio found gets a new course in account {destAccount || '—'} and a
            full content copy.{' '}
            {sendOverwrite
              ? 'Once a copy succeeds, existing courses in that account with the same course code are deleted (a Canvas admin can restore them). Check the dry run’s “Replaces” column first.'
              : 'Running it twice makes duplicate courses, and cancelling does not remove copies already made. Do a dry run first.'}
          </p>
          <label className={styles.field}>
            <span className={styles.label}>Type {confirmWord} to confirm</span>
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
