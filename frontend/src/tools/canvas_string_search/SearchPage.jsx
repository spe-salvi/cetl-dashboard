/** Dashboard page for Canvas String Search; wires the form, progress card and results table to useStringSearch. */
import SearchForm from './SearchForm.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'
import { useStringSearch, JOB_STATE } from './useStringSearch.js'
import styles from './SearchPage.module.css'

/** Lays out the form and progress card in the sidebar and the results on the right. */
export default function SearchPage() {
  const search = useStringSearch()

  const isRunning    = search.state === JOB_STATE.RUNNING
  const isComplete   = search.state === JOB_STATE.COMPLETE
  const isError      = search.state === JOB_STATE.ERROR
  const showProgress = isRunning || isComplete || isError

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <h2 className={styles.pageTitle}>Canvas String Search</h2>
        <p className={styles.pageDesc}>
          Search one or more courses' assignments, discussions, pages, quizzes,
          module links, and announcements for a string — or run the built-in
          library-link check across all of them at once.
        </p>
      </header>

      <div className={styles.layout}>
        <aside className={styles.sidebar}>
          <div className={styles.card}>
            <h3 className={styles.cardTitle}>Configure search</h3>
            <SearchForm
              onSubmit={(payload, setFormError) => search.startSearch(payload, setFormError)}
              onAbort={search.abortSearch}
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
                progress={search.progress}
                stats={search.stats}
                error={search.error}
                onReset={search.reset}
              />
            </div>
          )}
        </aside>

        <section className={styles.results}>
          {isComplete ? (
            <ResultsTable
              rows={search.rows}
              downloadUrl={search.downloadUrl}
              onReset={search.reset}
            />
          ) : (
            <div className={styles.emptyResults}>
              {isRunning ? (
                <>
                  <div className={styles.spinner} />
                  <p>Search in progress…</p>
                </>
              ) : (
                <>
                  <div className={styles.emptyIcon}>⊙</div>
                  <p>Results will appear here when the search completes.</p>
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
