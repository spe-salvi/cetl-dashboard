import DownloadCourseContentForm from './DownloadCourseContentForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useDownloadCourseContent, JOB_STATE } from './useDownloadCourseContent.js'
import styles from './DownloadCourseContentPage.module.css'

/** The Course Content Downloader page: form and progress on the left, per-course results on the right. */
export default function DownloadCourseContentPage() {
  const run = useDownloadCourseContent()

  const isRunning   = run.state === JOB_STATE.RUNNING
  const isComplete  = run.state === JOB_STATE.COMPLETE
  const isError     = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Course Content Downloader</h2>
        <p className={styles.pageDesc}>
          Exports every course in a Canvas term as a Common Cartridge (
          <code>.imscc</code>) file and packages them into a single
          AES-256 encrypted ZIP archive. The Canvas environment this run
          targets is fixed for the whole dashboard process, not chosen
          per run.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure run</h3>
            <DownloadCourseContentForm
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
                  <p>Exporting course content…</p>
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
