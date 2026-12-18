import { useState } from 'react'
import { useCanvasInstances } from '../../shared/components/CanvasInstancePicker.jsx'
import RespondusForm from './RespondusForm.jsx'
import ProgressView  from './ProgressView.jsx'
import ResultsTable   from './ResultsTable.jsx'
import PlanView       from './PlanView.jsx'
import OutcomeView    from './OutcomeView.jsx'
import { useRespondusAudit, JOB_STATE } from './useRespondusAudit.js'
import { useRespondusUpdate, UPDATE_STATE } from './useRespondusUpdate.js'
import styles from './RespondusPage.module.css'
import own from './UpdateView.module.css'

const PREPARE_LABELS = { running: 'Preparing…', done: 'Update prepared', failed: 'Update failed' }
const APPLY_LABELS = { running: 'Applying…', done: 'Update applied', failed: 'Update failed' }

/** The figures shown once Prepare or Apply finishes. */
function updatePills(update) {
  if (update.state === UPDATE_STATE.APPLIED) {
    const s = update.outcome.stats
    return [
      { label: 'courses', value: s.courses },
      { label: 'changes made', value: s.steps - s.failed_steps },
      s.failed_steps > 0 && { label: 'changes failed', value: s.failed_steps },
      s.courses_to_check > 0 && { label: 'to check by hand', value: s.courses_to_check },
    ].filter(Boolean)
  }
  const s = update.plan.stats
  return [
    { label: 'courses with exams', value: s.with_exams },
    { label: 'to change', value: s.to_change },
    s.failed > 0 && { label: 'could not be read', value: s.failed },
  ].filter(Boolean)
}

/**
 * Dashboard page for Respondus LockDown Browser settings, in two parts:
 * Audit checks each course and changes nothing; Update prepares the fixes
 * on the Canvas side (tab, module, links, guides, practice quizzes,
 * publishing), lets courses be left out, and applies them. The form's
 * terms and courses carry over between the two.
 */
export default function RespondusPage() {
  const [mode, setMode] = useState('audit')
  const audit = useRespondusAudit()
  const update = useRespondusUpdate()
  const [skip, setSkip] = useState([])
  // The Canvas instances a run can use; if this fails the form just runs on Live.
  const instances = useCanvasInstances('respondus_settings')

  const auditRunning = audit.state === JOB_STATE.RUNNING
  const updateBusy = update.state === UPDATE_STATE.PREPARING || update.state === UPDATE_STATE.APPLYING
  const busy = auditRunning || updateBusy
  const isUpdate = mode === 'update'

  /** Starts Prepare with every course included. */
  function prepare(payload, setFormError) {
    setSkip([])
    update.prepare(payload, setFormError)
  }

  /** Back to an empty Update tab. */
  function resetUpdate() {
    setSkip([])
    update.reset()
  }

  const isComplete = audit.state === JOB_STATE.COMPLETE
  const auditProgress = (audit.state !== JOB_STATE.IDLE) && (
    <ProgressView progress={audit.progress} stats={audit.stats} error={audit.error} onReset={audit.reset} />
  )
  const updateDone = update.state === UPDATE_STATE.PLANNED || update.state === UPDATE_STATE.APPLIED
  const updateProgress = (update.state !== UPDATE_STATE.IDLE) && (
    <ProgressView
      progress={update.progress}
      stats={updateDone ? {} : null}
      error={update.error}
      onReset={resetUpdate}
      labels={update.state === UPDATE_STATE.PREPARING || update.state === UPDATE_STATE.PLANNED
        ? PREPARE_LABELS : APPLY_LABELS}
      pills={updateDone ? updatePills(update) : []}
    />
  )
  const progressCard = isUpdate ? updateProgress : auditProgress
  const progressTitle = (isUpdate ? updateDone : isComplete) ? 'Summary' : 'Progress'

  let results
  if (isUpdate) {
    if (update.state === UPDATE_STATE.APPLIED) {
      results = <OutcomeView outcome={update.outcome} warnings={update.warnings} onReset={resetUpdate} />
    } else if (update.plan && (update.state === UPDATE_STATE.PLANNED || update.state === UPDATE_STATE.APPLYING)) {
      results = (
        <PlanView
          plan={update.plan}
          skip={skip}
          onToggle={id => setSkip(s => (s.includes(id) ? s.filter(x => x !== id) : [...s, id]))}
          onSetSkip={setSkip}
          onApply={() => update.apply(skip)}
          onReset={resetUpdate}
          applying={update.state === UPDATE_STATE.APPLYING}
        />
      )
    } else {
      results = <Placeholder running={update.state === UPDATE_STATE.PREPARING} runningText="Preparing the update…"
                             idleText="Prepare the update to see every change before anything is made in Canvas." />
    }
  } else if (isComplete) {
    results = <ResultsTable rows={audit.rows} instance={audit.instance} downloadUrl={audit.downloadUrl}
                            onReset={audit.reset} />
  } else {
    results = <Placeholder running={auditRunning} runningText="Audit running…"
                           idleText="Results will appear here when the audit completes." />
  }

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Respondus Settings Audit</h2>
        <p className={styles.pageDesc}>
          Respondus LockDown Browser setup for the selected term(s). Audit checks each course’s LockDown
          Browser tab, practice quizzes and student help items without changing anything. Update makes those
          changes in Canvas for courses with Respondus exams.
        </p>
        <div className={own.tabs} role="tablist" aria-label="Respondus part">
          {[['audit', 'Audit'], ['update', 'Update']].map(([key, text]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={mode === key}
              className={`${own.tab} ${mode === key ? own.tabActive : ''}`}
              disabled={busy && mode !== key}
              onClick={() => setMode(key)}
            >
              {text}
            </button>
          ))}
        </div>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>{isUpdate ? 'Prepare update' : 'Configure audit'}</h3>
            <RespondusForm
              onSubmit={isUpdate ? prepare : (payload, setFormError) => audit.startAudit(payload, setFormError)}
              onAbort={isUpdate ? update.abort : audit.abortAudit}
              disabled={busy}
              running={isUpdate ? update.state === UPDATE_STATE.PREPARING : auditRunning}
              submitLabel={isUpdate ? 'Prepare update' : 'Run audit'}
              runningLabel={isUpdate ? 'Preparing…' : 'Running…'}
              instances={instances}
            />
          </div>

          {progressCard && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>{progressTitle}</h3>
              {progressCard}
            </div>
          )}
        </aside>

        <section className={styles.results}>{results}</section>
      </div>
    </div>
  )
}

/** The empty results area: a spinner while running, a hint otherwise. */
function Placeholder({ running, runningText, idleText }) {
  return (
    <div className={styles.emptyResults}>
      {running ? (
        <>
          <div className={styles.spinner} />
          <p>{runningText}</p>
        </>
      ) : (
        <>
          <div className={styles.emptyIcon}>⊙</div>
          <p>{idleText}</p>
        </>
      )}
    </div>
  )
}
