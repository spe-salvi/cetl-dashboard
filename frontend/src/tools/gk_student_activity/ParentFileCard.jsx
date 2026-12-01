/**
 * ParentFileCard — sidebar card for the stored parent email file (the Slate
 * export of Partnership students and their parents' emails). Upload it once;
 * every run then adds Mom / Dad / Legal Guardian email columns for the
 * students it can match. Backend: GET/POST/DELETE /api/gk_student_activity/parents_file.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { formatDetail } from './useGkActivityReport.js'
import styles from './ParentFileCard.module.css'

const FILE_URL = '/api/gk_student_activity/parents_file'

/** Shows the stored file (or that there isn't one) with Upload/Replace and Remove buttons. */
export default function ParentFileCard({ disabled }) {
  const [stored, setStored] = useState(null)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const inputRef = useRef(null)

  /** Reload what's stored from the server. */
  const refresh = useCallback(async () => {
    try {
      const res = await fetch(FILE_URL)
      const body = await res.json().catch(() => null)
      if (!res.ok) throw new Error(formatDetail(body?.detail) || `Couldn't load the parent file (${res.status}).`)
      setStored(body?.filename ? body : null)
      setError(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => { refresh() }, [refresh])

  /** Upload the picked file, replacing any stored one; a 422 shows its reason. */
  async function upload(file) {
    if (!file) return
    setBusy(true)
    setError(null)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await fetch(FILE_URL, { method: 'POST', body: formData })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(formatDetail(body.detail) || 'Upload failed.')
      setStored(body)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  /** Remove the stored file. */
  async function remove() {
    setBusy(true)
    setError(null)
    try {
      const res = await fetch(FILE_URL, { method: 'DELETE' })
      if (!res.ok) throw new Error('Remove failed.')
      setStored(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={styles.container}>
      <p className={styles.hint}>
        The Slate export of Partnership students and parents (.xlsx or .csv).
        Students are matched by email; anyone not in the report is ignored.
      </p>

      {loaded && (stored ? (
        <div className={styles.meta}>
          <span className={styles.filename} title={stored.filename}>{stored.filename}</span>
          <span className={styles.detail}>
            {stored.student_count.toLocaleString()} students · uploaded{' '}
            {new Date(stored.uploaded_at).toLocaleDateString()}
          </span>
        </div>
      ) : (
        <p className={styles.empty}>No file uploaded. The parent email columns will be blank.</p>
      ))}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button
          type="button"
          className={styles.button}
          onClick={() => inputRef.current?.click()}
          disabled={disabled || busy}
        >
          {stored ? 'Replace file' : 'Upload file'}
        </button>
        {stored && (
          <button type="button" className={styles.remove} onClick={remove} disabled={disabled || busy}>
            Remove
          </button>
        )}
        <input
          ref={inputRef}
          type="file"
          accept=".xlsx,.csv"
          className={styles.hidden}
          aria-label="Parent email file"
          onChange={e => { upload(e.target.files[0]); e.target.value = '' }}
        />
      </div>
    </div>
  )
}
