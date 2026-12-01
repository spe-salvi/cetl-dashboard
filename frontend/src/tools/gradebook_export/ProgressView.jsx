import styles from './ProgressView.module.css'

/** One labelled number in the summary row (total / succeeded / failed). */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * The progress/summary card: live step and log while running, counts and the
 * archive download link when finished, or the error with a Start over button.
 */
export default function ProgressView({ messages, summary, warnings, error, downloadUrl, onReset }) {
  const isComplete = !!summary
  const lastMessage = messages[messages.length - 1]
  // The current step is shown on its own line; the log holds earlier steps only.
  const earlierMessages = messages.slice(0, -1)

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Run failed</p>
            <p className={styles.errorMsg}>{error}</p>
          </div>
        </div>
        <button className={styles.resetBtn} onClick={onReset}>
          ← Start over
        </button>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      <p className={styles.phase}>
        {isComplete ? 'Export complete' : 'Exporting gradebooks…'}
      </p>

      {!isComplete && lastMessage && (
        <p className={styles.desc}>{lastMessage}</p>
      )}

      {!isComplete && earlierMessages.length > 0 && (
        <div className={styles.messageLog}>
          {earlierMessages.map((m, i) => (
            <p key={i} className={styles.logLine}>{m}</p>
          ))}
        </div>
      )}

      {warnings?.length > 0 && (
        <div className={styles.warnBox}>
          {warnings.map((w, i) => <p key={i} className={styles.warnMsg}>{w}</p>)}
        </div>
      )}

      {isComplete && (
        <div className={styles.metrics}>
          <StatPill label="total"     value={(summary.total_courses || 0).toLocaleString()} />
          <StatPill label="succeeded" value={(summary.succeeded || 0).toLocaleString()} />
          <StatPill label="failed"    value={(summary.failed || 0).toLocaleString()} />
        </div>
      )}

      {isComplete && summary.total_courses === 0 && (
        <p className={styles.desc}>No courses found for this term.</p>
      )}

      {isComplete && summary.total_courses > 0 && !downloadUrl && (
        <p className={styles.desc}>No courses succeeded — no archive was produced.</p>
      )}

      {isComplete && downloadUrl && (
        <a className={styles.downloadLink} href={downloadUrl} download>
          ↓ Download encrypted archive
        </a>
      )}
    </div>
  )
}
