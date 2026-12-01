import PortfolioCopyForm from './PortfolioCopyForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useProfilesAndConfig, usePortfolioCopy, JOB_STATE } from './usePortfolioCopy.js'
import styles from './PortfolioCopyPage.module.css'

/**
 * Portfolio Copy page at /portfolio_copy: the run form and progress card
 * on the left, the results table on the right once a run completes.
 */
export default function PortfolioCopyPage() {
  const { profiles, betaConfigured, testConfigured } = useProfilesAndConfig()
  const run = usePortfolioCopy()

  const isRunning = run.state === JOB_STATE.RUNNING
  const isComplete = run.state === JOB_STATE.COMPLETE
  const isError = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError
  const isSearchMode = run.summary?.profile === 'tenure_promotion'

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Portfolio Copy</h2>
        <p className={styles.pageDesc}>
          Copies EXISTING faculty portfolio courses into a review sub-account: Faculty
          Awards (scans configured department sub-accounts, "FA-" code prefix) or
          Tenure &amp; Promotion (looks up portfolios by email, "-R" code suffix).
          Distinct from Portfolio Provisioning, which creates the original course.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Run</h3>
            <PortfolioCopyForm
              profiles={profiles}
              betaConfigured={betaConfigured}
              testConfigured={testConfigured}
              onSubmit={(payload, setFormError) => run.startRun(payload, setFormError)}
              onAbort={run.abortRun}
              disabled={isRunning}
              running={isRunning}
            />
          </div>

          {showProgress && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>{isComplete ? 'Summary' : 'Progress'}</h3>
              <ProgressView
                progress={run.progress}
                summary={run.summary}
                error={run.error}
                onReset={run.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={run.rows}
              isSearchMode={isSearchMode}
              downloadUrl={run.downloadUrl}
              onReset={run.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Run in progress…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here once a run completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
