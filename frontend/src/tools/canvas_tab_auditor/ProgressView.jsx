import styles from './ProgressView.module.css'

/** One labelled number in the completed-audit summary. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Progress card: a progress bar while the audit runs, summary counts once `stats` arrive,
 * or the failure message with a Start over button when `error` is set.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Audit failed</p>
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
        {isComplete ? 'Audit complete' : 'Auditing…'}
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

      <div className={styles.barMeta}>
        <span className={styles.mono}>
          {progress.completed.toLocaleString()} / {progress.total.toLocaleString()}
        </span>
        <span className={styles.mono}>{progress.pct ?? 0}%</span>
      </div>

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="courses"      value={stats.total_courses?.toLocaleString()} />
          <StatPill label="with tool"    value={stats.courses_enabled?.toLocaleString()} />
          <StatPill label="without tool" value={stats.courses_disabled?.toLocaleString()} />
          {stats.errors > 0 && (
            <StatPill label="errors" value={stats.errors} />
          )}
          <StatPill label="success rate" value={`${stats.success_rate}%`} />
        </div>
      )}
    </div>
  )
}
