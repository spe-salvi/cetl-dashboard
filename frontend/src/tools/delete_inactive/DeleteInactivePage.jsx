import DeleteInactiveForm from './DeleteInactiveForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useDeleteInactive, JOB_STATE } from './useDeleteInactive.js'
import styles from './DeleteInactivePage.module.css'

/**
 * Dashboard page for the Delete Inactive Enrollments tool: form and
 * progress in the sidebar, the results table once a run completes.
 */
export default function DeleteInactivePage() {
  const run = useDeleteInactive()

  const isRunning    = run.state === JOB_STATE.RUNNING
  const isComplete    = run.state === JOB_STATE.COMPLETE
  const isError       = run.state === JOB_STATE.ERROR
  const showProgress  = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Delete Inactive Enrollments</h2>
        <p className={styles.pageDesc}>
          Deletes inactive Canvas enrollments (all roles) for a term and
          writes a SIS-import rollback CSV before touching anything. The
          Canvas environment this run targets is fixed for the whole
          dashboard process, not chosen per run — always dry-run first.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure run</h3>
            <DeleteInactiveForm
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
                progress={run.progress}
                stats={run.stats}
                warnings={run.warnings}
                error={run.error}
                rollbackUrl={run.rollbackUrl}
                onReset={run.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={run.rows}
              rollbackUrl={run.rollbackUrl}
              downloadUrl={run.downloadUrl}
              dryRun={run.stats?.dry_run}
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
