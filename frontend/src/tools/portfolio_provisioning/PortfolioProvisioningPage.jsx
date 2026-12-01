/**
 * Page for Portfolio Provisioning: form card on the left, single-hire result
 * or batch progress/summary under it, and the batch results table on the right.
 */
import { useState } from 'react'
import PortfolioProvisioningForm from './PortfolioProvisioningForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useSingleHire, useBatch, JOB_STATE } from './usePortfolioProvisioning.js'
import styles from './PortfolioProvisioningPage.module.css'

/** Card body for a finished single-hire request (ambiguity is shown in the form instead). */
function SingleResult({ result }) {
  if (!result) return null
  if (result.status === 'ambiguous_professor' || result.status === 'ambiguous_department') {
    return null // candidate picker is rendered inline in the form
  }
  const isSuccess = result.status === 'success'
  return (
    <div className={isSuccess ? styles.singleSuccess : styles.singleFailure}>
      <p className={styles.singleStatus}>{isSuccess ? 'Resolved' : 'Failed'}</p>
      {result.resolved_user && <p>Professor: {result.resolved_user}</p>}
      {result.resolved_department && <p>Department: {result.resolved_department}</p>}
      {result.course_code && <p>Course code: {result.course_code}</p>}
      {result.course_id && <p>Course ID: {result.course_id}</p>}
      {result.error && <p className={styles.singleError}>{result.error}</p>}
    </div>
  )
}

/** Top-level page component; owns the active tab and both flows' hooks. */
export default function PortfolioProvisioningPage() {
  const [tab, setTab] = useState('single')
  const single = useSingleHire()
  const batch = useBatch()

  const isBatchRunning = batch.state === JOB_STATE.RUNNING
  const isBatchComplete = batch.state === JOB_STATE.COMPLETE
  const isBatchError = batch.state === JOB_STATE.ERROR
  const showBatchProgress = isBatchRunning || isBatchComplete || isBatchError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Portfolio Provisioning</h2>
        <p className={styles.pageDesc}>
          Creates a new faculty portfolio course for a newly hired professor in the
          correct department sub-account (Canvas's Course Template auto-applies) and
          enrolls them as an active teacher. Distinct from Portfolio Copy, which copies
          existing portfolios into review sub-accounts — this provisions the original.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Provision</h3>
            <PortfolioProvisioningForm
              tab={tab}
              onTabChange={setTab}
              singleProps={{
                onSubmit: single.submit,
                loading: single.loading,
                result: single.result,
                onReset: single.reset,
              }}
              batchProps={{
                onSubmit: (file, options, setFormError) => batch.startRun(file, options, setFormError),
                onAbort: batch.abortRun,
                disabled: isBatchRunning,
                running: isBatchRunning,
              }}
            />
          </div>

          {tab === 'single' && single.result && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>Result</h3>
              <SingleResult result={single.result} />
            </div>
          )}

          {tab === 'batch' && showBatchProgress && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>{isBatchComplete ? 'Summary' : 'Progress'}</h3>
              <ProgressView
                progress={batch.progress}
                stats={batch.stats}
                skipped={batch.skipped}
                error={batch.error}
                onReset={batch.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {tab === 'batch' && isBatchComplete ? (
            <ResultsTable rows={batch.rows} downloadUrl={batch.downloadUrl} onReset={batch.reset} />
          ) : (
            <div className={styles.emptyResults}>
              {tab === 'batch' && isBatchRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Run in progress…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>
                    {tab === 'single'
                      ? 'Resolve a professor and department to preview or provision a course.'
                      : 'Batch results will appear here once a run completes.'}
                  </p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
