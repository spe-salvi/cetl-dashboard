import { useState } from 'react'
import SetupForm from './SetupForm.jsx'
import PreviewPanel from './PreviewPanel.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useUploadBlanks, JOB_STATE } from './useUploadBlanks.js'
import styles from './UploadBlanksPage.module.css'

/**
 * The Upload Blank Submissions page at /upload_blanks. The left card picks the course,
 * assignment and students to omit; the right side shows the preview, then the results.
 */
export default function UploadBlanksPage() {
  const run = useUploadBlanks()
  const [preview, setPreview] = useState(null)

  const isRunning  = run.state === JOB_STATE.RUNNING
  const isComplete = run.state === JOB_STATE.COMPLETE
  const isError    = run.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  /** "New upload": clear the finished run and its preview, keeping the course and assignment picked. */
  function startOver() {
    run.reset()
    setPreview(null)
  }

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Upload Blank Submissions</h2>
        <p className={styles.pageDesc}>
          Submits a blank PDF on behalf of every active student who hasn't submitted an
          assignment yet. The Test Student and anyone you omit are skipped. Preview first; the
          upload only goes to the students shown in the preview.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Choose assignment</h3>
            <SetupForm
              preview={isComplete ? null : preview}
              onPreviewed={p => { run.reset(); setPreview(p) }}
              onSelectionChange={() => setPreview(null)}
              onUpload={(payload, setFormError) => run.startUpload(payload, setFormError)}
              onAbort={run.abortUpload}
              running={isRunning}
            />
          </div>

          {showProgress && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>{isComplete ? 'Summary' : 'Progress'}</h3>
              <ProgressView progress={run.progress} stats={run.stats} warnings={run.warnings}
                error={run.error} onReset={startOver} />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable rows={run.rows} downloadUrl={run.downloadUrl} onReset={startOver} />
          ) : preview ? (
            <PreviewPanel preview={preview} />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <><div className={styles.spinner} /><p>Upload in progress…</p></>
              ) : (
                <><div className={styles.emptyIcon}>⊙</div><p>Pick a course and assignment, then Preview.</p></>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
