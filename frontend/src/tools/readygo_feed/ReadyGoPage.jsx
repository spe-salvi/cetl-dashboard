/** Top-level page for the ReadyGo Feed tool (form, progress, segment list). */
import ReadyGoForm from './ReadyGoForm.jsx'
import ProgressView from './ProgressView.jsx'
import SegmentList from './SegmentList.jsx'
import { useReadyGoFeed, JOB_STATE } from './useReadyGoFeed.js'
import styles from './ReadyGoPage.module.css'

/** Wires the run form, progress card and segment list to useReadyGoFeed. */
export default function ReadyGoPage() {
  const run = useReadyGoFeed()

  const isRunning  = run.state === JOB_STATE.RUNNING
  const isComplete = run.state === JOB_STATE.COMPLETE
  const isError    = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>ReadyGo Feed</h2>
        <p className={styles.pageDesc}>
          Build ReadyGo course-feed segments for a term's online (-OL-) courses,
          split by grad/undergrad and session length. Each segment downloads as
          its own CSV, matching ReadyGo's expected upload format. Rerunning a
          term also gives a changes file per segment: the courses added and
          removed since that term's previous run.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure run</h3>
            <ReadyGoForm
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
                error={run.error}
                onReset={run.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <SegmentList
              segments={run.segments}
              segmentDownloadUrl={run.segmentDownloadUrl}
              segmentChangesUrl={run.segmentChangesUrl}
              comparedWith={run.stats?.compared_with ?? null}
              onReset={run.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Fetching courses and building segments…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Segments will appear here when the run completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
