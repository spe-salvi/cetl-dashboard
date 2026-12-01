/**
 * Dashboard page for the TII Clarity Courses tool: form and progress in the
 * sidebar, results table in the main area, all driven by useTiiClarityCourses.
 */
import TiiClarityForm from './TiiClarityForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useTiiClarityCourses, JOB_STATE } from './useTiiClarityCourses.js'
import styles from './TiiClarityPage.module.css'

/** Lays out the form, progress card and results for one scan at a time. */
export default function TiiClarityPage() {
  const scan = useTiiClarityCourses()

  const isRunning    = scan.state === JOB_STATE.RUNNING
  const isComplete    = scan.state === JOB_STATE.COMPLETE
  const isError         = scan.state === JOB_STATE.ERROR
  const showProgress    = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>TII Clarity Courses</h2>
        <p className={styles.pageDesc}>
          Scan Canvas courses across multiple terms for assignments using
          Turnitin Clarity (Writing Clarity or Standard Clarity) and export
          them as an Excel feed file.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure scan</h3>
            <TiiClarityForm
              onSubmit={(payload, setFormError) => scan.startScan(payload, setFormError)}
              onAbort={scan.abortScan}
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
                progress={scan.progress}
                stats={scan.stats}
                error={scan.error}
                onReset={scan.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={scan.rows}
              downloadUrl={scan.downloadUrl}
              onReset={scan.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Scanning courses…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the scan completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
