/**
 * Sidebar card for the stored Center for Academic Success (CAS) report: shows what is
 * stored and lets staff upload, replace, or remove it.
 */
import { useRef } from 'react'
import styles from './ReportPanel.module.css'

/** Formats an ISO timestamp in the viewer's locale, falling back to the raw string. */
function formatWhen(iso) {
  try { return new Date(iso).toLocaleString() } catch { return iso }
}

/**
 * Displays the stored report's name and row counts (from useReport) with
 * Upload/Replace and Remove buttons. The visible button clicks a hidden
 * file input; `disabled` is set while an audit is running.
 */
export default function ReportPanel({ report, loaded, busy, error, onUpload, onDelete, disabled }) {
  const inputRef = useRef(null)

  /** Sends the picked file to onUpload and clears the input so the same file can be picked again. */
  function handlePick(e) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (file) onUpload(file)
  }

  return (
    <div className={styles.panel}>
      <p className={styles.hint}>
        Upload the Center for Academic Success approved-accommodations report (.xlsx).
        Every audit in this mode is compared against it automatically.
      </p>

      {report ? (
        <div className={styles.info}>
          <span className={styles.name} title={report.filename}>{report.filename}</span>
          <span className={styles.meta}>
            Uploaded {formatWhen(report.uploaded_at)}
          </span>
          <span className={styles.meta}>
            {report.approved_rows.toLocaleString()} approved ·{' '}
            {report.canvas_relevant_rows.toLocaleString()} relevant to Canvas
            {report.unparseable_course_rows > 0 && (
              <> · {report.unparseable_course_rows.toLocaleString()} with an unreadable course</>
            )}
          </span>
        </div>
      ) : (
        loaded && <span className={styles.empty}>No report uploaded yet</span>
      )}

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button
          type="button"
          className={styles.button}
          disabled={busy || disabled}
          onClick={() => inputRef.current?.click()}
        >
          {busy ? 'Working…' : report ? 'Replace report' : 'Upload report (.xlsx)'}
        </button>
        {report && (
          <button
            type="button"
            className={styles.delete}
            disabled={busy || disabled}
            onClick={onDelete}
          >
            Remove
          </button>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".xlsx"
        className={styles.hidden}
        onChange={handlePick}
      />
    </div>
  )
}
