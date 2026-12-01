/**
 * ProgressView — sidebar card for ol_student_activity: the current progress
 * message while running, a summary of stats when done, or the error.
 */
import styles from './ProgressView.module.css'

/** One labelled number in the summary grid. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Shows run progress, then the finished-run summary (rows, failing count,
 * and a warning if any Canvas requests failed), or the error with a reset button.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats
  const failing = stats?.failing_count || 0
  const failedRequests = stats?.failed_request_count || 0
  const coursesFailed = stats?.courses_failed || []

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
        {isComplete ? 'Report complete' : 'Building report…'}
      </p>

      {!isComplete && progress.desc && (
        <p className={styles.desc}>{progress.desc}</p>
      )}

      <div className={styles.barTrack}>
        <div
          className={`${styles.barFill} ${isComplete ? styles.barDone : ''}`}
          style={{ width: isComplete ? '100%' : '60%' }}
        />
      </div>

      {isComplete && stats?.row_count === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No report rows were produced</p>
            <p className={styles.errorMsg}>Check the term and level filter.</p>
          </div>
        </div>
      )}

      {isComplete && failedRequests > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>
              {failedRequests.toLocaleString()} Canvas request(s) failed
            </p>
            <p className={styles.errorMsg}>
              Some rows may be missing or show zero counts.
              {coursesFailed.length > 0 && ` Courses left out entirely: ${coursesFailed.join(', ')}.`}
            </p>
          </div>
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="term" value={stats.term_name} />
          <StatPill label="rows" value={stats.row_count?.toLocaleString()} />
          <StatPill label="undergrad" value={(stats.counts_by_level?.undergrad || 0).toLocaleString()} />
          <StatPill label="grad" value={(stats.counts_by_level?.grad || 0).toLocaleString()} />
          <StatPill label="failing" value={failing.toLocaleString()} />
          {stats.excluded_assignment_count > 0 && (
            <StatPill label="excluded assignments" value={stats.excluded_assignment_count.toLocaleString()} />
          )}
          {failedRequests > 0 && (
            <StatPill label="failed requests" value={failedRequests.toLocaleString()} />
          )}
        </div>
      )}
    </div>
  )
}
