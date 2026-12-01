/**
 * Sidebar card for a teacher activity run: the current step and earlier
 * steps while running, summary counts and any skipped-item warnings when
 * done, or the error with a "Start over" button.
 */
import styles from './ProgressView.module.css'

/** One labelled number in the summary row (e.g. "12 courses"). */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/** Shows progress, the finished summary, or the failure, depending on which props are set. */
export default function ProgressView({ messages, warnings = [], stats, error, onReset }) {
  const isComplete = !!stats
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
        {isComplete ? 'Run complete' : 'Building report…'}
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

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="rows"     value={(stats.row_count || 0).toLocaleString()} />
          <StatPill label="courses"  value={(stats.course_count || 0).toLocaleString()} />
          <StatPill label="teachers" value={(stats.teacher_count || 0).toLocaleString()} />
          {stats.warning_count > 0 && (
            <StatPill label="skipped" value={stats.warning_count.toLocaleString()} />
          )}
        </div>
      )}

      {isComplete && warnings.length > 0 && (
        <div>
          <p className={styles.desc}>Warnings</p>
          <div className={styles.messageLog}>
            {warnings.map((m, i) => (
              <p key={i} className={styles.logLine}>{m}</p>
            ))}
          </div>
        </div>
      )}

      {isComplete && stats?.row_count === 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>No rows produced</p>
            <p className={styles.errorMsg}>
              Check the term ID and the online-section marker.
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
