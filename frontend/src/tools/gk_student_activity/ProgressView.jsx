/**
 * ProgressView — sidebar card for gk_student_activity: the current progress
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
 * Shows run progress, then the finished-run summary (courses, students, how
 * many have no activity, and a warning if any Canvas requests failed), or the
 * error with a reset button.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats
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

      {isComplete && stats.course_count === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No GK courses found</p>
            <p className={styles.errorMsg}>
              No course in {stats.term_name} has {stats.search_term} in its SIS course ID.
            </p>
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
              Some students may be missing from the report.
              {coursesFailed.length > 0 && ` Courses left out entirely: ${coursesFailed.join(', ')}.`}
            </p>
          </div>
        </div>
      )}

      {isComplete && (
        <div className={styles.metrics}>
          <StatPill label="term" value={stats.term_name} />
          <StatPill label="courses" value={(stats.course_count || 0).toLocaleString()} />
          <StatPill label="students" value={(stats.student_count || 0).toLocaleString()} />
          <StatPill label="no activity" value={(stats.row_count || 0).toLocaleString()} />
          {stats.parent_file_loaded && (
            <StatPill label="with parent emails" value={(stats.parents_matched || 0).toLocaleString()} />
          )}
          {stats.parent_file_loaded && stats.parents_unmatched > 0 && (
            <StatPill label="not in parent file" value={stats.parents_unmatched.toLocaleString()} />
          )}
          {failedRequests > 0 && (
            <StatPill label="failed requests" value={failedRequests.toLocaleString()} />
          )}
        </div>
      )}
    </div>
  )
}
