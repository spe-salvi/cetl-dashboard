import GradebookExportForm from './GradebookExportForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useGradebookExport, JOB_STATE } from './useGradebookExport.js'
import styles from './GradebookExportPage.module.css'

/**
 * The Gradebook Export dashboard page: form and progress panel on the left,
 * per-course results on the right, all driven by useGradebookExport.
 */
export default function GradebookExportPage() {
  const run = useGradebookExport()

  const isRunning   = run.state === JOB_STATE.RUNNING
  const isComplete  = run.state === JOB_STATE.COMPLETE
  const isError     = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Gradebook Export</h2>
        <p className={styles.pageDesc}>
          Exports gradebook CSVs for every active course in a term and packages
          them into a single AES-256 encrypted ZIP archive. The gradebook CSV
          export isn't part of Canvas's documented API — it needs a session
          cookie and CSRF token, not just an API token.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure run</h3>
            <GradebookExportForm
              onSubmit={(payload, setFormError) => run.startRun(payload, setFormError)}
              onAbort={run.abortRun}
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
                messages={run.messages}
                summary={run.summary}
                warnings={run.warnings}
                error={run.error}
                downloadUrl={run.downloadUrl}
                onReset={run.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              courses={run.courses}
              downloadUrl={run.downloadUrl}
              onReset={run.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Exporting gradebooks…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the run completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
