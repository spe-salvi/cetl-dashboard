/**
 * ActivityPage — the Online Student Activity dashboard page. Wires the form,
 * progress card and results table to the useActivityReport hook.
 */
import ActivityForm from './ActivityForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useActivityReport, JOB_STATE } from './useActivityReport.js'
import styles from './ActivityPage.module.css'

/** Lays out the sidebar (form + progress) and the results area, switching on the job state. */
export default function ActivityPage() {
  const report = useActivityReport()

  const isRunning    = report.state === JOB_STATE.RUNNING
  const isComplete    = report.state === JOB_STATE.COMPLETE
  const isError        = report.state === JOB_STATE.ERROR
  const showProgress   = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Online Student Activity</h2>
        <p className={styles.pageDesc}>
          Build a per-student, per-course activity report for online sections
          in a term — current grade, missing/late assignments, page views,
          and last activity — split into undergrad and grad workbook sheets.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure report</h3>
            <ActivityForm
              onSubmit={(payload, setFormError) => report.startReport(payload, setFormError)}
              onAbort={report.abortReport}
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
