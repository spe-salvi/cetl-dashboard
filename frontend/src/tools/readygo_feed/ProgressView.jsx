/** Progress / summary card for a ReadyGo Feed run. */
import styles from './ProgressView.module.css'

/** One labelled number in the run summary row. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Shows the progress bar while a run is going, the summary pills once it
 * has finished, a warning when no courses matched, or the error message.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats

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
        {isComplete ? 'Feed built' : 'Fetching courses…'}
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

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="courses matched" value={stats.total_courses?.toLocaleString()} />
          {stats.skipped_empty > 0 && (
            <StatPill label="skipped (no active teacher or student)" value={stats.skipped_empty.toLocaleString()} />
          )}
          <StatPill label="semester type" value={stats.semester_type} />
          <StatPill label="Canvas instance" value={stats.env} />
        </div>
      )}

      {isComplete && stats?.total_courses === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No matching courses were found</p>
            <p className={styles.errorMsg}>
              Check the term ID, search term, and Canvas instance (live/beta).
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
