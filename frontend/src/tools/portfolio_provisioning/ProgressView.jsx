/** Batch progress card: progress bar while running, then the summary counts or the error. */
import styles from './ProgressView.module.css'

/** One labelled count in the summary row. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/** Shows the error if there is one, otherwise progress, skipped rows and (when done) stats. */
export default function ProgressView({ progress, stats, skipped, error, onReset }) {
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
        <button className={styles.resetBtn} onClick={onReset}>← Start over</button>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      <p className={styles.phase}>{isComplete ? (stats.dry_run ? 'Dry run complete' : 'Run complete') : 'Provisioning…'}</p>

      {progress.desc && <p className={styles.desc}>{progress.desc}</p>}

      <div className={styles.barTrack}>
        <div
          className={`${styles.barFill} ${isComplete ? styles.barDone : ''}`}
          style={{ width: `${Math.max(progress.pct || 0, isComplete ? 100 : 0)}%` }}
        />
      </div>

      {progress.total > 0 && (
        <div className={styles.barMeta}>
          <span className={styles.mono}>{progress.completed.toLocaleString()} / {progress.total.toLocaleString()}</span>
          <span className={styles.mono}>{progress.pct ?? 0}%</span>
        </div>
      )}

      {skipped?.length > 0 && (
        <div className={styles.warnBox}>
          <p className={styles.warnMsg}>{skipped.length} row(s) skipped (blank Professor/Department):</p>
          {skipped.map((s, i) => <p key={i} className={styles.warnMsg}>{s}</p>)}
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="total" value={stats.total?.toLocaleString()} />
          <StatPill label="succeeded" value={stats.succeeded?.toLocaleString()} />
          <StatPill label="needs review" value={stats.needs_review?.toLocaleString()} />
          <StatPill label="failed" value={stats.failed?.toLocaleString()} />
          <StatPill label="skipped" value={stats.skipped?.toLocaleString()} />
        </div>
      )}
    </div>
  )
}
