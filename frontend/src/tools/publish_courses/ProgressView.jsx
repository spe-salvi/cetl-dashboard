import styles from './ProgressView.module.css'

/** One small "number + label" badge in the run summary, e.g. "3 success". */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * The progress card: a progress bar while the run is going, a summary of counts when it's done,
 * or the error message with a "Start over" button if it failed.
 */
export default function ProgressView({ progress, stats, error, onReset }) {
  const isComplete = !!stats
  const failed = stats?.counts?.failed || 0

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
        {isComplete
          ? (stats.dry_run ? 'Preview complete' : 'Run complete')
          : (progress.desc?.toLowerCase().includes('resolv') ? 'Resolving term…' : 'Applying…')}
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

      {isComplete && failed > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>{failed} course{failed === 1 ? '' : 's'} failed</p>
            <p className={styles.errorMsg}>
              Canvas rejected the action — commonly, unpublishing a course
              that already has student submissions. See the results below
              for details.
            </p>
          </div>
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="matched"    value={stats.matched_filter?.toLocaleString()} />
          <StatPill label="success"    value={(stats.counts?.success || 0).toLocaleString()} />
          <StatPill label="skipped"    value={(stats.counts?.skipped || 0).toLocaleString()} />
          {stats.dry_run
            ? <StatPill label="would apply" value={(stats.counts?.dry_run || 0).toLocaleString()} />
            : <StatPill label="failed" value={failed.toLocaleString()} />}
        </div>
      )}
    </div>
  )
}
