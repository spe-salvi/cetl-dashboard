import { useState } from 'react'
import styles from './RespondusForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * Sidebar form for the Respondus Settings audit: terms plus concurrency.
 * Validates locally, then hands the payload (and a setter for server-side
 * validation messages) to `onSubmit`.
 */
export default function RespondusForm({ onSubmit, onAbort, disabled, running }) {
  const [termIds, setTermIds] = useState([])
  const [concurrency, setConcurrency] = useState(20)
  const [error, setError] = useState('')

  /** Returns an error message for the current inputs, or '' when they are valid. */
  function validate() {
    if (termIds.length === 0) return 'Pick at least one term.'
    if (termIds.some(s => !/^\d+$/.test(s))) return 'Term IDs must be whole numbers.'
    const conc = Number(concurrency)
    if (concurrency === '' || !Number.isInteger(conc) || conc < 1 || conc > 50) {
      return 'Concurrency must be a whole number between 1 and 50.'
    }
    return ''
  }

  /** Validates, then submits `{ term_ids, concurrency }` to the page. */
  function handleSubmit(e) {
    e.preventDefault()
    const err = validate()
    if (err) { setError(err); return }
    setError('')

    const payload = {
      term_ids: termIds.map(Number),
      concurrency: Number(concurrency),
    }
    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_ids">Terms</label>
        <TermPicker
          id="term_ids"
          className={styles.input}
          multiple
          value={termIds}
          onChange={setTermIds}
          disabled={disabled}
        />
        <p className={styles.hint}>
          Required — this tool makes ~7 API calls per course, so at least one term must be specified.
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

      {error && <p className={styles.error} role="alert">{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : 'Run audit'}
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
