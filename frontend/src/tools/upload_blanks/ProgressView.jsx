import styles from './ProgressView.module.css'

/** One small "number + label" badge in the run summary. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * The progress card: a progress bar while blanks upload, the counts when done (plus any
 * warnings), or the error with a "Start over" button if the run failed.
 */
export default function ProgressView({ progress, stats, warnings = [], error, onReset }) {
  const isComplete = !!stats
  const counts = stats?.counts || {}

  if (error) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>✕</span>
          <div>
            <p className={styles.errorTitle}>Upload failed</p>
            <p className={styles.errorMsg}>{error}</p>
          </div>
        </div>
        <button className={styles.resetBtn} onClick={onReset}>← Start over</button>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      <p className={styles.phase}>{isComplete ? 'Upload complete' : 'Uploading blanks…'}</p>

      {!isComplete && progress.desc && <p className={styles.desc}>{progress.desc}</p>}

      <div className={styles.barTrack}>
        <div
          className={`${styles.barFill} ${isComplete ? styles.barDone : ''}`}
          style={{ width: `${Math.max(progress.pct || 0, isComplete ? 100 : 0)}%` }}
        />
      </div>

      {progress.total > 0 && (
        <div className={styles.barMeta}>
          <span className={styles.mono}>{progress.completed} / {progress.total}</span>
          <span className={styles.mono}>{progress.pct ?? 0}%</span>
        </div>
      )}

      {isComplete && warnings.map(w => (
        <div key={w} className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <p className={styles.errorMsg}>{w}</p>
        </div>
      ))}

      {isComplete && (
        <div className={styles.metrics}>
          <StatPill label="uploaded" value={counts.uploaded || 0} />
          <StatPill label="failed"   value={counts.failed || 0} />
          <StatPill label="skipped"  value={counts.skipped || 0} />
        </div>
      )}
    </div>
  )
}
