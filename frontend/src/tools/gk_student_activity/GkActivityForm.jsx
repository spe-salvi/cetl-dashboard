/**
 * GkActivityForm — the "Configure report" form: a spring term (dropdown or
 * typed name) and advanced options. Validates locally, then hands the
 * request body to `onSubmit`.
 */
import { useState } from 'react'
import styles from './GkActivityForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

const API_BASE = '/api/gk_student_activity'

/**
 * Renders the form; the term picker loads this tool's spring-only term list.
 * `onSubmit(payload, setError)` receives the POST body plus a setter so
 * server-side 422s can show inline.
 */
export default function GkActivityForm({ onSubmit, onAbort, disabled, running }) {
  const [termId, setTermId] = useState('')
  const [termName, setTermName] = useState('')
  const [useTermName, setUseTermName] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [searchTerm, setSearchTerm] = useState('')
  const [concurrency, setConcurrency] = useState(20)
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
    setError('')

    const payload = { concurrency: Number(concurrency) }
    if (useTermName) payload.term_name = termName.trim()
    else payload.term_id = Number(termId)
    if (searchTerm.trim()) payload.search_term = searchTerm.trim()

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="term">Term</label>
        {!useTermName ? (
          <TermPicker
            id="term"
            className={styles.input}
            value={termId}
            onChange={setTermId}
            endpoint={`${API_BASE}/terms`}
            disabled={disabled}
          />
        ) : (
          <input
            id="term"
            className={styles.input}
            type="text"
            placeholder="Exact term name, e.g. Spring 2027"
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
            <label className={styles.label} htmlFor="search_term">GK course marker</label>
            <input
              id="search_term"
              className={styles.input}
              type="text"
              placeholder="Defaults to -GK"
              value={searchTerm}
              onChange={e => setSearchTerm(e.target.value)}
              disabled={disabled}
              autoComplete="off"
            />
            <p className={styles.hint}>
              Text in the SIS course ID that marks a GK Chesterton course.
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
