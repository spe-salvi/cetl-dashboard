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

/**
 * Progress card: the latest progress message while running, then the
 * summary counts (and any sub-accounts that could not be scanned) when
 * done, or the error with a Start over button.
 */
export default function ProgressView({ progress, summary, error, onReset }) {
  const isComplete = !!summary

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
      <p className={styles.phase}>
        {isComplete ? (summary.dry_run ? 'Dry run complete' : 'Run complete') : 'Copying portfolios…'}
      </p>

      {progress?.desc && <p className={styles.desc}>{progress.desc}</p>}

      {!isComplete && (
        <div className={styles.barTrack}>
          <div className={styles.barIndeterminate} />
        </div>
      )}

      {isComplete && summary && (
        <div className={styles.metrics}>
          <StatPill label="scanned" value={summary.portfolios_scanned?.toLocaleString()} />
          {summary.profile === 'tenure_promotion' && (
            <StatPill label="not found" value={summary.portfolios_not_found?.toLocaleString()} />
          )}
          <StatPill label="succeeded" value={summary.copies_succeeded?.toLocaleString()} />
          <StatPill label="failed" value={summary.copies_failed?.toLocaleString()} />
          {summary.overwrite && (
            <StatPill
              label={summary.dry_run ? 'old to delete' : 'old deleted'}
              value={(summary.old_courses_deleted ?? 0).toLocaleString()}
            />
          )}
        </div>
      )}

      {isComplete && summary.sub_accounts_failed?.length > 0 && (
        <p className={`${styles.warnBox} ${styles.warnMsg}`} role="alert">
          Could not scan: {summary.sub_accounts_failed.join(', ')}. Portfolios in
          {summary.sub_accounts_failed.length === 1 ? ' that sub-account were' : ' those sub-accounts were'} not copied.
        </p>
      )}
    </div>
  )
}
