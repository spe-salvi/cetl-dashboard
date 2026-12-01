import RespondusForm from './RespondusForm.jsx'
import ProgressView  from './ProgressView.jsx'
import ResultsTable   from './ResultsTable.jsx'
import { useRespondusAudit, JOB_STATE } from './useRespondusAudit.js'
import styles from './RespondusPage.module.css'

/**
 * Dashboard page for the Respondus Settings audit: the form and progress
 * card on the left, the per-course summary table on the right.
 */
export default function RespondusPage() {
  const audit = useRespondusAudit()

  const isRunning    = audit.state === JOB_STATE.RUNNING
  const isComplete   = audit.state === JOB_STATE.COMPLETE
  const isError      = audit.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Respondus Settings Audit</h2>
        <p className={styles.pageDesc}>
          Check LockDown Browser tab visibility, practice quiz setup, and required
          course materials for the selected term(s).
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure audit</h3>
            <RespondusForm
              onSubmit={(payload, setFormError) => audit.startAudit(payload, setFormError)}
              onAbort={audit.abortAudit}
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
                progress={audit.progress}
                stats={audit.stats}
                error={audit.error}
                onReset={audit.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={audit.rows}
              downloadUrl={audit.downloadUrl}
              onReset={audit.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Audit running…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the audit completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
