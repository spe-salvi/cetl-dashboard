import styles from './ProgressView.module.css'

/** One labelled number in the summary row (total / succeeded / failed). */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * The progress card: a bar while running, warnings, then the summary and
 * archive download link once done — or the error box if the run failed.
 */
export default function ProgressView({ progress, summary, warnings, error, downloadUrl, onReset }) {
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
        <button className={styles.resetBtn} onClick={onReset}>
          ← Start over
        </button>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      <p className={styles.phase}>
        {isComplete ? 'Export complete' : 'Exporting course content…'}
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

      {warnings?.length > 0 && (
        <div className={styles.warnBox}>
          {warnings.map((w, i) => <p key={i} className={styles.warnMsg}>{w}</p>)}
        </div>
      )}

      {isComplete && (
        <div className={styles.metrics}>
          <StatPill label="total"     value={summary.total_courses?.toLocaleString()} />
          <StatPill label="succeeded" value={summary.succeeded?.toLocaleString()} />
          <StatPill label="failed"    value={summary.failed?.toLocaleString()} />
        </div>
      )}

      {isComplete && summary.total_courses === 0 && (
        <p className={styles.desc}>No courses found for this term.</p>
      )}

      {isComplete && summary.total_courses > 0 && !downloadUrl && (
        <p className={styles.desc}>No courses succeeded — no archive was produced.</p>
      )}

      {isComplete && downloadUrl && (
        <a className={styles.downloadLink} href={downloadUrl} download>
          ↓ Download encrypted archive
        </a>
      )}
    </div>
  )
}
