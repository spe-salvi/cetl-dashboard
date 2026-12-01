/**
 * ActivityForm — the "Configure report" form: term (dropdown or typed name),
 * academic level, and advanced options. Validates locally, then hands the
 * request body to `onSubmit`.
 */
import { useState } from 'react'
import styles from './ActivityForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * Renders the form; the term picker loads the term list for the typed account.
 * `onSubmit(payload, setError)` receives the POST body plus a setter so
 * server-side 422s can show inline.
 */
export default function ActivityForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [termId, setTermId] = useState('')
  const [termName, setTermName] = useState('')
  const [useTermName, setUseTermName] = useState(false)
  const [level, setLevel] = useState('both')
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [searchTerm, setSearchTerm] = useState('')
  const [failingThreshold, setFailingThreshold] = useState('')
  const [concurrency, setConcurrency] = useState(20)
  const [submissionConcurrency, setSubmissionConcurrency] = useState(5)
  const [error, setError] = useState('')

  /** Checks the inputs, builds the POST body (only sending fields the user filled in), and submits. */
  function handleSubmit(e) {
    e.preventDefault()

    if (!useTermName && !termId) {
      setError('Select a term, or switch to entering a term name.')
      return
    }
    if (useTermName && !termName.trim()) {
      setError('Enter a term name.')
      return
    }
    if (!useTermName && !/^\d+$/.test(termId)) {
      setError('Term ID must be a whole number.')
      return
    }
    if (concurrency < 1 || concurrency > 50) {
      setError('Concurrency must be between 1 and 50.')
      return
    }
    if (submissionConcurrency < 1 || submissionConcurrency > 20) {
      setError('Submissions concurrency must be between 1 and 20.')
      return
    }
    setError('')

    const payload = {
      level,
      concurrency: Number(concurrency),
      submission_concurrency: Number(submissionConcurrency),
    }
    if (useTermName) payload.term_name = termName.trim()
    else payload.term_id = Number(termId)
    if (accountId.trim()) payload.account_id = Number(accountId.trim())
    if (searchTerm.trim()) payload.search_term = searchTerm.trim()
    if (failingThreshold.trim()) payload.failing_threshold = Number(failingThreshold.trim())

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
        <label className={styles.label} htmlFor="term">Term</label>
        {!useTermName ? (
          <TermPicker
            id="term"
            className={styles.input}
            value={termId}
            onChange={setTermId}
            accountId={accountId}
            disabled={disabled}
          />
        ) : (
          <input
            id="term"
            className={styles.input}
            type="text"
            placeholder="Exact term name, e.g. Fall 2026"
            value={termName}
            onChange={e => setTermName(e.target.value)}
            disabled={disabled}
            autoComplete="off"
          />
        )}
        <button
          type="button"
          className={styles.advancedToggle}
          onClick={() => setUseTermName(v => !v)}
          disabled={disabled}
        >
          {useTermName ? 'Pick from the term list instead' : "Don't see it? Enter the term name"}
        </button>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="level">Academic level</label>
        <select
          id="level"
          className={styles.input}
          value={level}
          onChange={e => setLevel(e.target.value)}
          disabled={disabled}
        >
          <option value="both">Undergrad + grad</option>
          <option value="undergrad">Undergrad only</option>
          <option value="grad">Grad only</option>
        </select>
      </div>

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
            <p className={styles.hint}>
              SIS-course-id substring that marks a section as online — matched locally, never sent to Canvas as a search filter.
            </p>
          </div>

          <div className={styles.field}>
            <label className={styles.label} htmlFor="failing_threshold">Failing threshold</label>
            <input
              id="failing_threshold"
              className={styles.input}
              type="number"
              min={0}
              max={100}
              placeholder="Defaults to 60"
              value={failingThreshold}
              onChange={e => setFailingThreshold(e.target.value)}
              disabled={disabled}
            />
            <p className={styles.hint}>
              A score of exactly 0 is never flagged failing — ungraded students look identical to a literal 0% at this stage.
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
              value={concurrency}
              onChange={e => setConcurrency(e.target.value)}
              disabled={disabled}
            />
          </div>

          <div className={styles.field}>
            <label className={styles.label} htmlFor="submission_concurrency">Submissions concurrency</label>
            <input
              id="submission_concurrency"
              className={styles.input}
              type="number"
              min={1}
              max={20}
              value={submissionConcurrency}
              onChange={e => setSubmissionConcurrency(e.target.value)}
              disabled={disabled}
            />
            <p className={styles.hint}>
              Kept tighter than the general concurrency — the submissions endpoint returns all of a course's data in one call and is the heaviest, most rate-limit-prone request.
            </p>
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
