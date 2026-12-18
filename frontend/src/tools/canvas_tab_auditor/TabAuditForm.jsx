import { useState } from 'react'
import styles from './TabAuditForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * Form for starting an audit: the tab label to look for and the terms. Checks the inputs in the browser before calling `onSubmit`.
 */
export default function TabAuditForm({ onSubmit, onAbort, disabled, running }) {
  const [toolName, setToolName] = useState('')
  const [termParts, setTermParts] = useState([])
  const [error, setError] = useState('')

  /** Returns the first problem with the inputs as a message, or '' if they're fine. */
  function validate() {
    if (!toolName.trim()) return 'Enter a tool/tab name to search for.'
    if (termParts.length === 0) return 'Pick at least one term.'
    if (termParts.some(s => !/^\d+$/.test(s) || Number(s) <= 0)) {
      return 'Term IDs must be positive whole numbers, separated by commas.'
    }
    return ''
  }

  /** Validates, then hands the cleaned-up request body (and the error setter) to the page. */
  function handleSubmit(e) {
    e.preventDefault()
    const err = validate()
    if (err) { setError(err); return }
    setError('')

    onSubmit({
      tool_name: toolName.trim(),
      term_ids: termParts.map(Number),
    }, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="tool_name">Tool / tab name</label>
        <input
          id="tool_name"
          className={styles.input}
          type="text"
          placeholder='e.g. "LockDown Browser", "Zoom", "BigBlueButton"'
          value={toolName}
          onChange={e => setToolName(e.target.value)}
          disabled={disabled}
          autoComplete="off"
        />
        <p className={styles.hint}>
          Exact label as it appears in course navigation — checked against every course in the listed terms.
        </p>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_ids">Terms</label>
        <TermPicker
          id="term_ids"
          className={styles.input}
          multiple
          value={termParts}
          onChange={setTermParts}
          disabled={disabled}
        />
      </div>

      {error && <p className={styles.error}>{error}</p>}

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
