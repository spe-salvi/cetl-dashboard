import styles from './ProgressView.module.css'

/** One labelled number in the completed-run summary (e.g. "12 courses"). */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

const AUDIT_LABELS = { running: 'Auditing…', done: 'Audit complete', failed: 'Audit failed' }

/** The audit's summary figures. */
function auditPills(stats) {
  return [
    { label: 'courses', value: stats.total_courses?.toLocaleString() },
    { label: 'with errors', value: stats.courses_with_errors?.toLocaleString() },
    stats.api_errors > 0 && { label: 'API errors', value: stats.api_errors },
  ].filter(Boolean)
}

/**
 * Sidebar card body: a progress bar while a job runs, its figures once it
 * completes, or the error box with a "Start over" button. `labels` and
 * `pills` default to the audit's; the update passes its own.
 */
export default function ProgressView({ progress, stats, error, onReset, labels = AUDIT_LABELS, pills }) {
  const isComplete = !!stats

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>{labels.failed}</p>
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
        {isComplete ? labels.done : labels.running}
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

      {isComplete && (
        <div className={styles.metrics}>
          {(pills || auditPills(stats)).map(p => <StatPill key={p.label} label={p.label} value={p.value} />)}
        </div>
      )}
    </div>
  )
}
