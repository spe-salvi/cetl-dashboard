/**
 * Progress / summary panel for the Clarity scan: live phase and progress bar
 * while running, count pills and any skipped terms/courses once complete,
 * or the error with a start-over button.
 */
import styles from './ProgressView.module.css'

/** One labelled number in the completed-scan summary. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/** Shows the scan's progress, final stats, or error, depending on which props are set. */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats
  const failedTerms = stats?.terms_failed || []
  const failedCourses = stats?.courses_failed || []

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
        {isComplete
          ? 'Scan complete'
          : (progress.phase === 'courses' ? 'Scanning courses…' : 'Listing courses…')}
      </p>

      {progress.desc && (
        <p className={styles.desc}>{progress.desc}</p>
      )}

      {progress.phase === 'courses' && (
        <>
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
        </>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="terms scanned" value={stats.terms_scanned?.toLocaleString()} />
          <StatPill label="courses found" value={stats.courses_found?.toLocaleString()} />
          <StatPill label="assignments found" value={stats.assignments_found?.toLocaleString()} />
        </div>
      )}

      {isComplete && (failedTerms.length > 0 || failedCourses.length > 0) && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>Some of Canvas could not be scanned</p>
            {failedTerms.length > 0 && (
              <p className={styles.errorMsg}>Terms skipped: {failedTerms.join(', ')}</p>
            )}
            {failedCourses.length > 0 && (
              <p className={styles.errorMsg}>
                {failedCourses.length} course(s) skipped: {failedCourses.join(', ')}
              </p>
            )}
          </div>
        </div>
      )}

      {isComplete && stats?.assignments_found === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No Turnitin Clarity assignments found</p>
            <p className={styles.errorMsg}>
              Check the term list and Canvas instance (live/beta).
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
