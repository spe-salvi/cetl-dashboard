/**
 * Progress card for a running audit, and the summary card once it finishes
 * (or the error box if it failed). Rendered in AuditPage's sidebar.
 */
import styles from './ProgressView.module.css'

/** Formats a duration in seconds as "42s" or "3m 5s". */
function fmt(seconds) {
  const s = Math.round(seconds || 0)
  return s >= 60 ? `${Math.floor(s/60)}m ${s%60}s` : `${s}s`
}

/**
 * Pulls the summary numbers out of the backend's RunMetrics snapshot
 * (`{ elapsed_seconds, counters: {...}, providers: { canvas, persistent_cache } }`).
 */
export function summarizeMetrics(metrics) {
  const counters  = metrics?.counters || {}
  const providers = metrics?.providers || {}
  const pcache    = providers.persistent_cache || {}
  const canvas    = providers.canvas || {}
  const lookups   = (pcache.hits || 0) + (pcache.misses || 0)
  return {
    rowCount:  counters.row_count ?? 0,
    elapsed:   metrics?.elapsed_seconds || 0,
    apiCalls:  canvas.request_count ?? 0,
    apiErrors: canvas.error_count || 0,
    cacheRate: lookups ? Math.round((pcache.hits || 0) / lookups * 100) : 0,
  }
}

/** One labelled number in the completed-audit summary. */
function MetricPill({ label, value }) {
  return (
    <div className={styles.pill}>
      <span className={styles.pillValue}>{value}</span>
      <span className={styles.pillLabel}>{label}</span>
    </div>
  )
}

/**
 * Shows the current phase, a progress bar with step counts, and -- once
 * `metrics` arrive with the result -- rows found, run time, Canvas API calls
 * and cache hit rate. An `error` replaces all of that with a failure box.
 */
export default function ProgressView({ progress, phase, metrics, error, onReset }) {
  const isEnriching = phase === 'enriching'
  const isComplete  = !!metrics
  const summary     = summarizeMetrics(metrics)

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
      {/* Phase label */}
      <p className={styles.phase}>
        {isComplete ? 'Audit complete' : isEnriching ? 'Enriching…' : 'Auditing…'}
      </p>

      {/* Description */}
      {progress.desc && (
        <p className={styles.desc}>{progress.desc}</p>
      )}

      {/* Progress bar */}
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

      {/* Metrics summary — shown when complete */}
      {isComplete && metrics && (
        <div className={styles.metrics}>
          <MetricPill label="rows"         value={summary.rowCount.toLocaleString()} />
          <MetricPill label="total time"   value={fmt(summary.elapsed)} />
          <MetricPill label="API calls"    value={summary.apiCalls.toLocaleString()} />
          <MetricPill label="P-cache"      value={`${summary.cacheRate}%`} />
          {summary.apiErrors > 0 && (
            <MetricPill label="API errors" value={summary.apiErrors.toLocaleString()} />
          )}
        </div>
      )}
    </div>
  )
}
