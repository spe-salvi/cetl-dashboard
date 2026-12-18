import { useState } from 'react'
import { useCanvasInstances } from '../../shared/components/CanvasInstancePicker.jsx'
import CatechismForm from './CatechismForm.jsx'
import ProgressView  from './ProgressView.jsx'
import ResultsView   from './ResultsView.jsx'
import PlanView      from './PlanView.jsx'
import OutcomeView   from './OutcomeView.jsx'
import { useCatechismReview, JOB_STATE } from './useCatechismReview.js'
import { useCatechismUpdate, UPDATE_STATE } from './useCatechismUpdate.js'
import styles from './CatechismPage.module.css'
import own from './UpdateView.module.css'

const PREPARE_LABELS = { running: 'Preparing…', done: 'Update prepared', failed: 'Update failed' }
const APPLY_LABELS = { running: 'Applying…', done: 'Update applied', failed: 'Update failed' }

/** The figures shown once Prepare or Apply finishes. */
function updatePills(update) {
  if (update.state === UPDATE_STATE.APPLIED) {
    const s = update.outcome.stats
    return [
      { label: 'blueprints synced', value: `${s.blueprints_synced} / ${s.blueprints}` },
      { label: 'changes made', value: s.steps - s.failed_steps },
      s.failed_steps > 0 && { label: 'changes failed', value: s.failed_steps },
      s.sections_to_check > 0 && { label: 'sections to check', value: s.sections_to_check },
    ].filter(Boolean)
  }
  const s = update.plan.stats
  return [
    { label: 'sections', value: s.sections },
    s.sections_to_choose > 0 && { label: 'sections need a blueprint', value: s.sections_to_choose },
    s.failed > 0 && { label: 'could not be read', value: s.failed },
  ].filter(Boolean)
}

/**
 * Dashboard page for the Catechism Assessment, in two parts:
 * Review checks a term against the exam dates and changes nothing;
 * Update prepares the changes, lets each section's blueprint be changed,
 * and applies them in Canvas (dates, associations, sync, section clean-up).
 */
export default function CatechismPage() {
  const [mode, setMode] = useState('review')
  const review = useCatechismReview()
  const update = useCatechismUpdate()
  const [choices, setChoices] = useState({})
  // The Canvas instances a run can use; if this fails the form just runs on Live.
  const instances = useCanvasInstances('catechism_assessment')

  const reviewRunning = review.state === JOB_STATE.RUNNING
  const updateBusy = update.state === UPDATE_STATE.PREPARING || update.state === UPDATE_STATE.APPLYING
  const busy = reviewRunning || updateBusy
  const isUpdate = mode === 'update'

  /** Starts Prepare with fresh section choices. */
  function prepare(payload, setFormError) {
    setChoices({})
    update.prepare(payload, setFormError)
  }

  /** Back to an empty Update tab. */
  function resetUpdate() {
    setChoices({})
    update.reset()
  }

  const reviewProgress = (review.state !== JOB_STATE.IDLE) && (
    <ProgressView progress={review.progress} stats={review.stats} error={review.error} onReset={review.reset} />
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
  const progressCard = isUpdate ? updateProgress : reviewProgress
  const progressTitle = (isUpdate ? updateDone : review.state === JOB_STATE.COMPLETE) ? 'Summary' : 'Progress'

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Catechism Assessment</h2>
        <p className={styles.pageDesc}>
          The CCC Assessment exams for a term. Review checks the blueprints’ exam dates, locks, sync and
          associations, and each THE-101/110/115 section’s clean-up, without changing anything. Update
          makes those changes in Canvas.
        </p>
        <div className={own.tabs} role="tablist" aria-label="Catechism Assessment part">
          {[['review', 'Review'], ['update', 'Update']].map(([key, text]) => (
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
            <h3 className={styles.cardTitle}>{isUpdate ? 'Prepare update' : 'Configure review'}</h3>
            <CatechismForm
              mode={mode}
              instances={instances}
              onSubmit={isUpdate ? prepare : (payload, setFormError) => review.startReview(payload, setFormError)}
              onAbort={isUpdate ? update.abort : review.abortReview}
              disabled={busy}
              running={isUpdate ? update.state === UPDATE_STATE.PREPARING : reviewRunning}
            />
          </div>

          {progressCard && (
            <div className={styles.card}>
              <h3 className={styles.cardTitle}>{progressTitle}</h3>
              {progressCard}
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isUpdate ? (
            update.state === UPDATE_STATE.APPLIED ? (
              <OutcomeView outcome={update.outcome} warnings={update.warnings} onReset={resetUpdate} />
            ) : update.plan && (update.state === UPDATE_STATE.PLANNED || update.state === UPDATE_STATE.APPLYING) ? (
              <PlanView
                plan={update.plan}
                choices={choices}
                onChoose={(sectionId, blueprintId) => setChoices(c => ({ ...c, [sectionId]: blueprintId }))}
                onApply={() => update.apply(choices)}
                onReset={resetUpdate}
                applying={update.state === UPDATE_STATE.APPLYING}
              />
            ) : (
              <Placeholder running={update.state === UPDATE_STATE.PREPARING} runningText="Preparing the update…"
                           idleText="Prepare the update to see every change before anything is made in Canvas." />
            )
          ) : review.state === JOB_STATE.COMPLETE ? (
            <ResultsView
              rows={review.rows}
              warnings={review.warnings}
              downloadUrl={review.downloadUrl}
              onReset={review.reset}
            />
          ) : (
            <Placeholder running={reviewRunning} runningText="Review running…"
                         idleText="Results will appear here when the review completes." />
          )}
        </section>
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
