import { useState } from 'react'
import styles from './DownloadCourseContentForm.module.css'
import TermPicker from '../../shared/components/TermPicker.jsx'

/**
 * The run form: an optional term (blank = server default) plus Export
 * and Abort buttons. Rejects non-positive / non-whole term IDs locally
 * (only reachable through the picker's typed-ID fallback).
 */
export default function DownloadCourseContentForm({ onSubmit, onAbort, disabled, running }) {
  const [termId, setTermId] = useState('')
  const [error, setError] = useState('')

  /** Validate the term ID and hand the payload (with an error setter) to the page. */
  function handleSubmit(e) {
    e.preventDefault()
    setError('')

    const payload = {}
    if (termId) {
      const parsed = Number(termId)
      if (!Number.isInteger(parsed) || parsed <= 0) {
        setError('Term ID must be a positive whole number.')
        return
      }
      payload.term_id = parsed
    }

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="term_id">Term</label>
        <TermPicker
          id="term_id"
          className={styles.input}
          value={termId}
          onChange={setTermId}
          emptyOption="Default term"
          disabled={disabled}
        />
        <p className={styles.hint}>
          "Default term" uses the dashboard's configured default (
          <code className={styles.code}>CANVAS_TERM_ID</code>).
        </p>
      </div>

      <p className={styles.hint}>
        Exports every course in the term as a Common Cartridge (
        <code className={styles.code}>.imscc</code>) file and packages them
        into one AES-256 encrypted ZIP archive. This can take a while for a
        large term — the archive is ready when this run completes.
      </p>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Running…' : '▶ Export Courses'}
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
