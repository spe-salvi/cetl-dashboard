import styles from './ProgressView.module.css'

/** One labelled number in the summary row. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Sidebar card body: the progress bar while running, then the summary numbers and any
 * warnings (unreadable SIS IDs, unverifiable users) once done, or the error with a start-over button.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Report failed</p>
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
        {isComplete ? 'Report complete' : 'Scanning…'}
      </p>

      {progress.desc && (
        <p className={styles.desc}>{progress.desc}</p>
      )}

      <div className={styles.barTrack}>
        <div
          className={`${styles.barFill} ${isComplete ? styles.barDone : ''}`}
          style={{ width: `${Math.max(progress.pct || 0, isComplete ? 100 : 0)}%` }}
        />
      </div>

      {progress.total > 0 && (
        <div className={styles.barMeta}>
          <span className={styles.mono}>
            {progress.completed.toLocaleString()} / {progress.total.toLocaleString()}
          </span>
          <span className={styles.mono}>{progress.pct ?? 0}%</span>
        </div>
      )}

      {isComplete && stats?.permission_warning && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>Results may be unreliable</p>
            <p className={styles.errorMsg}>
              None of the scanned users have an SIS ID — the token likely
              lacks permission to read SIS IDs.
            </p>
          </div>
        </div>
      )}

      {isComplete && stats?.unverified > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>Some users could not be verified</p>
            <p className={styles.errorMsg}>
              Canvas would not return logins for {stats.unverified.toLocaleString()} user(s).
              They are kept in the results but may have an SIS ID on another login.
            </p>
          </div>
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="scanned"       value={stats.total_scanned?.toLocaleString()} />
          <StatPill label="without SIS"   value={stats.without_sis_id?.toLocaleString()} />
        </div>
      )}
    </div>
  )
}
