import styles from './ProgressView.module.css'

/** One small number-and-label tile in the run summary. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Sidebar card for a run in progress or finished: progress bar, warnings,
 * the final counts, a failed-deletions alert, and the rollback CSV link.
 * Shows only an error box (with Start over) when the run failed.
 */
export default function ProgressView({ progress, stats, warnings, error, rollbackUrl, onReset }) {
  const isComplete = !!stats
  const failed = stats?.deletions_failed || 0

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
          ? (stats.dry_run ? 'Dry run complete' : 'Deletion complete')
          : (progress.desc?.toLowerCase().includes('deleting') ? 'Deleting…' : 'Scanning…')}
      </p>

      {isComplete && stats.cutoff && (
        <p className={styles.desc}>
          Cutoff: enrollments updated before {new Date(stats.cutoff).toLocaleString()}
        </p>
      )}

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

      {warnings?.length > 0 && (
        <div className={styles.warnBox}>
          {warnings.map((w, i) => <p key={i} className={styles.warnMsg}>{w}</p>)}
        </div>
      )}

      {isComplete && !stats.dry_run && failed > 0 && (
        <div className={styles.errorBox}>
          <span className={styles.errorIcon}>⚠</span>
          <div>
            <p className={styles.errorTitle}>{failed} deletion{failed === 1 ? '' : 's'} failed</p>
            <p className={styles.errorMsg}>
              See the results below for detail. The rollback CSV still covers
              every targeted enrollment, including ones that failed to delete.
            </p>
          </div>
        </div>
      )}

      {isComplete && stats && (
        <div className={styles.metrics}>
          <StatPill label="courses"  value={stats.courses_scanned?.toLocaleString()} />
          <StatPill label="found"    value={stats.enrollments_found?.toLocaleString()} />
          <StatPill label="targeted" value={stats.enrollments_targeted?.toLocaleString()} />
          <StatPill label="skipped"  value={stats.enrollments_skipped?.toLocaleString()} />
          {stats.dry_run ? (
            <StatPill label="would delete" value={stats.enrollments_targeted?.toLocaleString()} />
          ) : (
            <>
              <StatPill label="deleted" value={stats.deletions_succeeded?.toLocaleString()} />
              <StatPill label="failed"  value={failed.toLocaleString()} />
            </>
          )}
        </div>
      )}

      {isComplete && rollbackUrl && (
        <a className={styles.rollbackLink} href={rollbackUrl} download>
          ↓ Download rollback CSV{stats.dry_run ? ' (preview)' : ''}
        </a>
      )}
    </div>
  )
}
