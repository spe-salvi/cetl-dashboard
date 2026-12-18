import { useState } from 'react'
import styles from './RespondusForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'
import CanvasInstancePicker, { onInstance } from '../../shared/components/CanvasInstancePicker.jsx'

/**
 * Sidebar form for the Respondus Settings audit: the terms to check and
 * which sections (online, on-ground, or both).
 * Validates locally, then hands the payload (and a setter for server-side
 * validation messages) to `onSubmit`.
 *
 * `instances` (from GET /instances) adds a Live / Beta / Test choice of
 * Canvas, shown only when there is more than one; the choice is kept
 * across Audit and Update and sent as `instance` when it isn't Live.
 */
export default function RespondusForm({
  onSubmit, onAbort, disabled, running, submitLabel = 'Run audit', runningLabel = 'Running…', instances = [],
}) {
  const [instance, setInstance] = useState('live')
  const [termIds, setTermIds] = useState([])
  const [delivery, setDelivery] = useState('online')
  const [error, setError] = useState('')

  /** Returns an error message for the current inputs, or '' when they are valid. */
  function validate() {
    if (termIds.length === 0) return 'Pick at least one term.'
    if (termIds.some(s => !/^\d+$/.test(s))) return 'Term IDs must be whole numbers.'
    return ''
  }

  /** Validates, then submits `{ term_ids, delivery }` to the page. */
  function handleSubmit(e) {
    e.preventDefault()
    const err = validate()
    if (err) { setError(err); return }
    setError('')

    const payload = { term_ids: termIds.map(Number), delivery }
    if (instance !== 'live') payload.instance = instance
    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <CanvasInstancePicker id="respondus_canvas" instances={instances} value={instance}
                            onChange={setInstance} disabled={disabled} />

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
        <label className={styles.label} htmlFor="delivery">Courses</label>
        <select
          id="delivery"
          className={styles.input}
          value={delivery}
          onChange={e => setDelivery(e.target.value)}
          disabled={disabled}
        >
          <option value="online">Online only</option>
          <option value="on_ground">On-ground only (includes hybrid)</option>
          <option value="all">Both online and on-ground</option>
        </select>
        <p className={styles.hint}>
          Online sections have “-OL-” in their SIS ID. Unpublished courses are always skipped.
        </p>
      </div>

      {error && <p className={styles.error} role="alert">{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? runningLabel : `${submitLabel}${onInstance(instances, instance)}`}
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
