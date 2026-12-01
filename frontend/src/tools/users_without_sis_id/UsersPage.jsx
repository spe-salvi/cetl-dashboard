import UsersForm from './UsersForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useUsersReport, JOB_STATE } from './useUsersReport.js'
import styles from './UsersPage.module.css'

/**
 * The Users Without SIS ID page: wires the form, progress card, and results table
 * to the useUsersReport hook and switches between them by job state.
 */
export default function UsersPage() {
  const report = useUsersReport()

  const isRunning    = report.state === JOB_STATE.RUNNING
  const isComplete   = report.state === JOB_STATE.COMPLETE
  const isError      = report.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Users Without SIS ID</h2>
        <p className={styles.pageDesc}>
          List every Canvas user in an account with no SIS ID, with an optional
          cross-check against each user's individual logins.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure report</h3>
            <UsersForm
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
                  <p>Report running…</p>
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
