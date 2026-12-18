/**
 * Accommodations Audit page. Two separate reports, picked at the top:
 *
 * - "Compare to CAS report": checks Canvas against the Center for Academic
 *   Success approved-accommodations report (extra time, split tests, spell
 *   check) and lists what's missing or unexpected.
 * - "Extensions & attempts": a stand-alone list of every student with a
 *   later-than-everyone quiz date or additional attempts. No standard to compare.
 *
 * Each mode keeps its own job, so switching back and forth doesn't lose
 * results.
 */
import { useState } from 'react'
import AuditForm    from './AuditForm.jsx'
import ReportPanel  from './ReportPanel.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import ExtensionsTable from './ExtensionsTable.jsx'
import ReconciliationPanel from './ReconciliationPanel.jsx'
import { useAudit, JOB_STATE } from './useAudit.js'
import { useReport } from './useReport.js'
import styles from './AuditPage.module.css'

const MODES = [
  {
    key: 'comparison',
    label: 'Compare to Center for Student Success report',
    desc: 'Extra time, split tests and spell check, checked against the Center for Student Success report.',
  },
  {
    key: 'extensions',
    label: 'Extensions & attempts',
    desc: 'Every student with a later quiz due date or additional attempts. Run it as needed; nothing to compare against.',
  },
]

/** Warning list shown above results when some quizzes couldn't be read. */
function Warnings({ warnings }) {
  if (!warnings.length) return null
  return (
    <div className={styles.warningBox} role="alert">
      <strong>Some accommodations could not be checked.</strong>
      <ul>
        {warnings.slice(0, 10).map((w, i) => <li key={i}>{w}</li>)}
      </ul>
      {warnings.length > 10 && <p>…and {warnings.length - 10} more.</p>}
    </div>
  )
}

/** Placeholder for the results column before (or while) a job runs. */
function EmptyResults({ running, label }) {
  return (
    <div className={styles.emptyResults}>
      {running ? (
        <>
          <div className={styles.spinner} />
          <p>{label} running…</p>
        </>
      ) : (
        <>
          <div className={styles.emptyIcon}>⊙</div>
          <p>Results will appear here when the {label.toLowerCase()} completes.</p>
        </>
      )}
    </div>
  )
}

/** The progress / summary card for one job. */
function ProgressCard({ job }) {
  const isComplete = job.state === JOB_STATE.COMPLETE
  const show = job.state !== JOB_STATE.IDLE
  if (!show) return null
  return (
    <div className={styles.card}>
      <h3 className={styles.cardTitle}>{isComplete ? 'Summary' : 'Progress'}</h3>
      <ProgressView
        progress={job.progress}
        phase={job.phase}
        metrics={job.metrics}
        error={job.error}
        onReset={job.reset}
      />
    </div>
  )
}

/**
 * Top-level page component: the mode switch, then the active mode's sidebar
 * (CAS report + form, or just the form) and results.
 */
export default function AuditPage() {
  const [mode, setMode] = useState('comparison')
  const audit = useAudit()
  const extensions = useAudit('/extensions')
  const report = useReport()
  const [view, setView] = useState('comparison') // 'comparison' | 'rows'

  const auditRunning = audit.state === JOB_STATE.RUNNING
  const extRunning = extensions.state === JOB_STATE.RUNNING
  const showComparison = view === 'comparison'

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Accommodations Audit</h2>
        <p className={styles.pageDesc}>
          Check Canvas quizzes against approved accommodations, or list the extensions and
          extra attempts instructors have given.
        </p>
      </header>

      <div className={styles.modeSwitch} role="tablist" aria-label="Report">
        {MODES.map(m => (
          <button
            key={m.key}
            role="tab"
            aria-selected={mode === m.key}
            className={`${styles.modeBtn} ${mode === m.key ? styles.modeBtnActive : ''}`}
            onClick={() => setMode(m.key)}
          >
            <span className={styles.modeLabel}>{m.label}</span>
            <span className={styles.modeDesc}>{m.desc}</span>
          </button>
        ))}
      </div>

      {mode === 'comparison' ? (
        <div className={styles.layout}>
          <aside className={styles.sidebar}>
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>1. Center for Student Success approved accommodations</h3>
              <ReportPanel
                report={report.report}
                loaded={report.loaded}
                busy={report.busy}
                error={report.error}
                onUpload={report.upload}
                onDelete={report.remove}
                disabled={auditRunning}
              />
            </div>

            <div className={styles.card}>
              <h3 className={styles.cardTitle}>2. What to check</h3>
              <AuditForm
                mode="comparison"
                hasReport={!!report.report}
                onSubmit={(payload, setFormError) => audit.startAudit(payload, setFormError)}
                onAbort={audit.abortAudit}
                disabled={auditRunning}
                running={auditRunning}
              />
            </div>

            <ProgressCard job={audit} />
          </aside>

          <section className={styles.results}>
            {audit.state === JOB_STATE.COMPLETE ? (
              <>
                <Warnings warnings={audit.warnings} />
                <div className={styles.tabs} role="tablist">
                  <button
                    role="tab"
                    aria-selected={showComparison}
                    className={`${styles.tab} ${showComparison ? styles.tabActive : ''}`}
                    onClick={() => setView('comparison')}
                  >
                    Center for Student Success comparison
                  </button>
                  <button
                    role="tab"
                    aria-selected={!showComparison}
                    className={`${styles.tab} ${!showComparison ? styles.tabActive : ''}`}
                    onClick={() => setView('rows')}
                  >
                    Canvas settings read ({audit.rows.length.toLocaleString()})
                  </button>
                </div>
                {showComparison ? (
                  <ReconciliationPanel jobId={audit.jobId} comparison={audit.comparison} />
                ) : (
                  <ResultsTable
                    rows={audit.rows}
                    downloadUrl={audit.downloadUrl}
                    onReset={audit.reset}
                  />
                )}
              </>
            ) : (
              <EmptyResults running={auditRunning} label="Audit" />
            )}
          </section>
        </div>
      ) : (
        <div className={styles.layout}>
          <aside className={styles.sidebar}>
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>Where to look</h3>
              <AuditForm
                mode="extensions"
                onSubmit={(payload, setFormError) => extensions.startAudit(payload, setFormError)}
                onAbort={extensions.abortAudit}
                disabled={extRunning}
                running={extRunning}
              />
            </div>

            <ProgressCard job={extensions} />
          </aside>

          <section className={styles.results}>
            {extensions.state === JOB_STATE.COMPLETE ? (
              <>
                <Warnings warnings={extensions.warnings} />
                <ExtensionsTable
                  rows={extensions.rows}
                  downloadUrl={extensions.downloadUrl}
                  onReset={extensions.reset}
                />
              </>
            ) : (
              <EmptyResults running={extRunning} label="Report" />
            )}
          </section>
        </div>
      )}
    </div>
  )
}
