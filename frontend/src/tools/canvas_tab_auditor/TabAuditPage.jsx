import TabAuditForm from './TabAuditForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable  from './ResultsTable.jsx'
import { useTabAudit, JOB_STATE } from './useTabAudit.js'
import styles from './TabAuditPage.module.css'

/**
 * Dashboard page for the Canvas tab auditor: the form and progress card on the left,
 * the results table on the right once the audit finishes.
 */
export default function TabAuditPage() {
  const audit = useTabAudit()

  const isRunning    = audit.state === JOB_STATE.RUNNING
  const isComplete   = audit.state === JOB_STATE.COMPLETE
  const isError      = audit.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Canvas Tab Auditor</h2>
        <p className={styles.pageDesc}>
          Check which courses have a specific tool or tab enabled in course navigation.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure audit</h3>
            <TabAuditForm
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
