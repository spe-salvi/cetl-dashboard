/** Input form for canvas_string_search: account, course SIS IDs, search mode/term, concurrency. */
import { useState } from 'react'
import styles from './SearchForm.module.css'

/**
 * Collects the search settings, checks them, and hands a request body to
 * onSubmit. Shows an Abort button while a search is running.
 */
export default function SearchForm({ onSubmit, onAbort, disabled, running }) {
  const [accountId, setAccountId] = useState('')
  const [courseSisIds, setCourseSisIds] = useState('')
  const [searchType, setSearchType] = useState('string')
  const [searchString, setSearchString] = useState('')
  const [concurrency, setConcurrency] = useState(20)
  const [error, setError] = useState('')

  /** Splits the SIS ID list, validates the inputs, and submits the payload. */
  function handleSubmit(e) {
    e.preventDefault()

    const ids = courseSisIds
      .split(/[\n,]/)
      .map(s => s.trim())
      .filter(Boolean)

    if (ids.length === 0) {
      setError('Enter at least one course SIS ID.')
      return
    }
    if (searchType === 'string' && !searchString.trim()) {
      setError('Enter a search string, or switch to library-link search.')
      return
    }
    if (concurrency < 1 || concurrency > 20) {
      setError('Concurrency must be between 1 and 20.')
      return
    }
    setError('')

    const payload = {
      course_sis_ids: ids,
      search_type: searchType,
      search_string: searchType === 'string' ? searchString.trim() : '',
      concurrency: Number(concurrency),
    }
    if (accountId.trim()) payload.account_id = Number(accountId.trim())

    onSubmit(payload, setError)
  }

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <div className={styles.field}>
        <label className={styles.label} htmlFor="account_id">Account ID</label>
        <input
          id="account_id"
          className={styles.input}
          type="text"
          placeholder="e.g. 1"
          value={accountId}
          onChange={e => setAccountId(e.target.value)}
          disabled={disabled}
          autoComplete="off"
        />
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="course_sis_ids">Course SIS IDs</label>
        <textarea
          id="course_sis_ids"
          className={styles.input}
          rows={4}
          placeholder={'One per line, or comma-separated\ne.g. 202610-PHL-212-A'}
          value={courseSisIds}
          onChange={e => setCourseSisIds(e.target.value)}
          disabled={disabled}
        />
        <p className={styles.hint}>Any that can't be resolved are reported, not fatal to the run.</p>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor="search_type">Search</label>
        <select
          id="search_type"
          className={styles.input}
          value={searchType}
          onChange={e => setSearchType(e.target.value)}
          disabled={disabled}
        >
          <option value="string">Custom string</option>
          <option value="library">Library link fragments (built-in list)</option>
        </select>
      </div>

      {searchType === 'string' && (
        <div className={styles.field}>
          <label className={styles.label} htmlFor="search_string">Search string</label>
          <input
            id="search_string"
            className={styles.input}
            type="text"
            placeholder="Text to find in titles/descriptions"
            value={searchString}
            onChange={e => setSearchString(e.target.value)}
            disabled={disabled}
            autoComplete="off"
          />
        </div>
      )}

      <div className={styles.field}>
        <label className={styles.label} htmlFor="concurrency">Concurrency</label>
        <input
          id="concurrency"
          className={styles.input}
          type="number"
          min={1}
          max={20}
          value={concurrency}
          onChange={e => setConcurrency(e.target.value)}
          disabled={disabled}
        />
      </div>

      {error && <p className={styles.error}>{error}</p>}

      <div className={styles.actions}>
        <button className={styles.submit} type="submit" disabled={disabled}>
          {running ? 'Searching…' : 'Search'}
        </button>
        {running && (
          <button className={styles.abort} type="button" onClick={onAbort}>
            Abort
          </button>
        )}
      </div>
    </form>
  )
}
