/** Progress/summary card for a running or finished MS LTI scan. */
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
 * Shows the progress bar while scanning, the stat pills once stats arrive,
 * a "nothing found" notice for an empty result, or the error with a Start over button.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Scan failed</p>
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
        {isComplete ? 'Scan complete' : 'Scanning courses…'}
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

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="courses scanned" value={stats.courses_found?.toLocaleString()} />
          <StatPill label="courses with matches" value={stats.courses_with_matches?.toLocaleString()} />
          <StatPill label="types found" value={stats.types_found?.toLocaleString()} />
        </div>
      )}

      {isComplete && stats?.types_found === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No Microsoft OneNote/Office 365 usage found</p>
            <p className={styles.errorMsg}>
              Check the term ID and Canvas instance (live/beta).
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
