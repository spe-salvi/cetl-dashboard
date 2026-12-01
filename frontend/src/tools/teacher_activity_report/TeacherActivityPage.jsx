import TeacherActivityForm from './TeacherActivityForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useTeacherActivityReport, JOB_STATE } from './useTeacherActivityReport.js'
import styles from './TeacherActivityPage.module.css'

/**
 * Dashboard page for the Teacher Activity Report: the form and progress
 * card in the sidebar, the results table (or a placeholder) on the right.
 */
export default function TeacherActivityPage() {
  const report = useTeacherActivityReport()

  const isRunning     = report.state === JOB_STATE.RUNNING
  const isComplete     = report.state === JOB_STATE.COMPLETE
  const isError         = report.state === JOB_STATE.ERROR
  const showProgress    = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Teacher Activity Report</h2>
        <p className={styles.pageDesc}>
          Per-student teacher activity for online sections in a term — last
          student interaction, ungraded assignment counts, and professor
          comment activity. Scraped from Canvas's teacher-activity page,
          since no REST endpoint exposes this data — the tool logs in to
          Canvas automatically for each run.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure report</h3>
            <TeacherActivityForm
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
                messages={report.messages}
                warnings={report.warnings}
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
