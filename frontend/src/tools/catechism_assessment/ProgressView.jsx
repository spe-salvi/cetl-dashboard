import styles from './ProgressView.module.css'

/** One labelled number in the completed-run summary. */
function StatPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

const REVIEW_LABELS = { running: 'Reviewing…', done: 'Review complete', failed: 'Review failed' }

/** The review's summary figures. */
function reviewPills(stats) {
  return [
    { label: 'blueprints with issues', value: `${stats.blueprints_with_issues ?? 0} / ${stats.blueprints ?? 0}` },
    { label: 'sections with issues', value: `${stats.sections_with_issues ?? 0} / ${stats.sections ?? 0}` },
    stats.sections_unassociated > 0 && { label: 'sections not associated', value: stats.sections_unassociated },
    stats.failed > 0 && { label: 'could not be read', value: stats.failed },
  ].filter(Boolean)
}

/**
 * Sidebar card body: a progress bar while a job runs, its figures once it
 * completes, or the error with a "Start over" button. `labels` and `pills`
 * default to the review's; the update passes its own.
 */
export default function ProgressView({ progress, stats, error, onReset, labels = REVIEW_LABELS, pills }) {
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
        <button className={styles.resetBtn} onClick={onReset}>← Start over</button>
      </div>
    )
  }

  return (
    <div className={styles.container}>
      <p className={styles.phase}>{isComplete ? labels.done : (progress.desc || labels.running)}</p>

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
          {(pills || reviewPills(stats)).map(p => <StatPill key={p.label} label={p.label} value={p.value} />)}
        </div>
      )}
    </div>
  )
}
