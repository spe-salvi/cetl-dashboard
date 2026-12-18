import PublishForm from './PublishForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { usePublishCourses, JOB_STATE } from './usePublishCourses.js'
import styles from './PublishPage.module.css'

/**
 * The Publish Courses page at /publish_courses. Shows the form, the progress card and the
 * results table, all driven by one usePublishCourses() hook.
 */
export default function PublishPage() {
  const run = usePublishCourses()

  const isRunning    = run.state === JOB_STATE.RUNNING
  const isComplete   = run.state === JOB_STATE.COMPLETE
  const isError      = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Publish Courses</h2>
        <p className={styles.pageDesc}>
          Bulk publish or unpublish every course in an enrollment term, optionally
          scoped to online or on-ground sections. Dry run previews are downloadable
          exactly like a real run's results.
        </p>
        <p className={styles.pageNote} role="note">
          <strong>Note:</strong> published courses that already have student submissions
          cannot be unpublished. Canvas refuses, and the run lists them as failed.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure run</h3>
            <PublishForm
              onSubmit={(payload, setFormError) => run.startReport(payload, setFormError)}
              onAbort={run.abortReport}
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
                error={run.error}
                onReset={run.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={run.rows}
              downloadUrl={run.downloadUrl}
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
