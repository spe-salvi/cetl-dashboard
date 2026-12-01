/**
 * GkActivityPage — the GK Student Activity dashboard page. Wires the form,
 * parent email file card, progress card and results table to the
 * useGkActivityReport hook.
 */
import GkActivityForm from './GkActivityForm.jsx'
import ParentFileCard from './ParentFileCard.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useGkActivityReport, JOB_STATE } from './useGkActivityReport.js'
import styles from './GkActivityPage.module.css'

/** Lays out the sidebar (form + progress) and the results area, switching on the job state. */
export default function GkActivityPage() {
  const report = useGkActivityReport()

  const isRunning    = report.state === JOB_STATE.RUNNING
  const isComplete   = report.state === JOB_STATE.COMPLETE
  const isError      = report.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>GK Student Activity</h2>
        <p className={styles.pageDesc}>
          Lists students in a term's GK Chesterton dual-enrollment courses
          who have never opened their course in Canvas.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure report</h3>
            <GkActivityForm
              onSubmit={(payload, setFormError) => report.startReport(payload, setFormError)}
              onAbort={report.abortReport}
              disabled={isRunning}
              running={isRunning}
            />
          </div>

          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Parent emails</h3>
            <ParentFileCard disabled={isRunning} />
          </div>

          {showProgress && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>
                {isComplete ? 'Summary' : 'Progress'}
              </h3>
              <ProgressView
                progress={report.progress}
                stats={report.stats}
                error={report.error}
                onReset={report.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={report.rows}
              downloadUrl={report.downloadUrl}
              onReset={report.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Building report…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the report completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
