import MsLtiForm from './MsLtiForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useMsLtiReport, JOB_STATE } from './useMsLtiReport.js'
import styles from './MsLtiPage.module.css'

/**
 * The /ms_lti_report dashboard page: form and progress in the sidebar,
 * results table on the right once a scan finishes. All job state comes
 * from useMsLtiReport.
 */
export default function MsLtiPage() {
  const scan = useMsLtiReport()

  const isRunning    = scan.state === JOB_STATE.RUNNING
  const isComplete    = scan.state === JOB_STATE.COMPLETE
  const isError         = scan.state === JOB_STATE.ERROR
  const showProgress    = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>MS LTI Report</h2>
        <p className={styles.pageDesc}>
          Scan a term's courses for Microsoft OneNote/Office 365 LTI usage
          across visible tabs, module items, and external-tool assignments.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure scan</h3>
            <MsLtiForm
              onSubmit={(payload, setFormError) => scan.startScan(payload, setFormError)}
              onAbort={scan.abortScan}
              disabled={isRunning}
              running={isRunning}
            />
          </div>

          {showProgress && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>
                {isComplete ? 'Summary' : 'Progress'}
              </h3>
              <ProgressView
                progress={scan.progress}
                stats={scan.stats}
                error={scan.error}
                onReset={scan.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={scan.rows}
              downloadUrl={scan.downloadUrl}
              onReset={scan.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Scanning courses…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the scan completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
