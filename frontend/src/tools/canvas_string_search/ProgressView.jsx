/**
 * Sidebar card for canvas_string_search: progress bar while running, then a
 * summary with not-found / failed courses and match counts, or an error box.
 */
import styles from './ProgressView.module.css'

/** One big-number stat with a caption underneath. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/** Shows the run's progress, its final summary, or the error that stopped it. */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats
  const notFound = stats?.courses_not_found || []
  const failed = stats?.courses_failed || []

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Search failed</p>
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
        {isComplete ? 'Search complete' : 'Searching…'}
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

      {isComplete && notFound.length > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>
              {notFound.length} course{notFound.length === 1 ? '' : 's'} not found
            </p>
            <p className={styles.errorMsg}>{notFound.join(', ')}</p>
          </div>
        </div>
      )}

      {isComplete && failed.length > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>
              {failed.length} course{failed.length === 1 ? '' : 's'} could not be searched
            </p>
            <p className={styles.errorMsg}>{failed.join(', ')}</p>
          </div>
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="courses found" value={stats.courses_found?.toLocaleString()} />
          <StatPill label="items matched" value={stats.items_found?.toLocaleString()} />
        </div>
      )}
    </div>
  )
}
