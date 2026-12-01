import { useState, useEffect, useRef } from 'react'
import styles from './TermPicker.module.css'

/** How long to wait after the Account ID box changes before reloading the list. */
const ACCOUNT_DEBOUNCE_MS = 400

/**
 * Builds the text shown for each term: its name ("Spring 2027"), with the ID
 * added only when two terms share a name, so they can still be told apart.
 */
function termLabels(terms) {
  const counts = {}
  for (const t of terms) counts[t.name] = (counts[t.name] || 0) + 1
  const labels = {}
  for (const t of terms) labels[String(t.id)] = counts[t.name] > 1 ? `${t.name} (ID ${t.id})` : t.name
  return labels
}

/**
 * Shared enrollment-term picker for tool forms. Shows term names, newest
 * first, and hands the form the numeric Canvas term ID(s) as strings.
 *
 * - Single mode: `value` is an ID string ('' = nothing picked); `onChange(id)`.
 * - Multiple mode: `value` is an array of ID strings; `onChange(ids)`. Picked
 *   terms show as removable chips under an "Add a term…" dropdown.
 * - `emptyOption`: label for the '' choice in single mode (e.g. "All terms")
 *   when leaving it blank is allowed; otherwise it reads "Select a term…".
 * - `accountId`: the form's Account ID box. When it holds a number the list is
 *   reloaded for that account, and picks that aren't in the new list are dropped.
 * - `endpoint`: where the list comes from (default the shared /api/terms);
 *   GK Student Activity passes its own spring-only list.
 *
 * If the list can't be loaded, it falls back to a text box for the term ID(s),
 * so a Canvas hiccup never blocks a run. The form renders its own <label>
 * pointing at `id`.
 */
export default function TermPicker({
  id,
  value,
  onChange,
  multiple = false,
  accountId = '',
  disabled = false,
  emptyOption = null,
  endpoint = '/api/terms',
  className = '',
}) {
  const [terms, setTerms] = useState([])
  const [status, setStatus] = useState('loading') // loading | ready | error
  const [fallbackText, setFallbackText] = useState('')

  // The prune-after-load step needs the latest value without re-running the fetch.
  const latest = useRef({ value, onChange, multiple })
  latest.current = { value, onChange, multiple }

  const account = /^\d+$/.test(String(accountId).trim()) ? String(accountId).trim() : ''

  useEffect(() => {
    let stale = false
    const url = account ? `${endpoint}?account_id=${account}` : endpoint
    const timer = setTimeout(() => {
      fetch(url)
        .then(r => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`)
          return r.json()
        })
        .then(list => {
          if (stale) return
          const loaded = Array.isArray(list) ? list : []
          setTerms(loaded)
          setStatus('ready')
          // Drop picks that don't exist in this account's list, so the form
          // can't submit a term the dropdown no longer shows.
          const known = new Set(loaded.map(t => String(t.id)))
          const { value: v, onChange: change, multiple: multi } = latest.current
          if (multi) {
            const kept = (v || []).filter(x => known.has(String(x)))
            if (kept.length !== (v || []).length) change(kept)
          } else if (v && !known.has(String(v))) {
            change('')
          }
        })
        .catch(() => {
          if (!stale) setStatus('error')
        })
    }, account ? ACCOUNT_DEBOUNCE_MS : 0)
    return () => {
      stale = true
      clearTimeout(timer)
    }
  }, [endpoint, account])

  const inputClass = `${className} ${styles.control}`.trim()

  if (status === 'error') {
    return (
      <div className={styles.wrap}>
        <input
          id={id}
          className={inputClass}
          type="text"
          inputMode="numeric"
          placeholder={multiple ? 'Term IDs, e.g. 120, 122' : 'Term ID, e.g. 122'}
          value={multiple ? fallbackText : value}
          onChange={e => {
            if (multiple) {
              setFallbackText(e.target.value)
              onChange(e.target.value.split(/[\s,]+/).map(s => s.trim()).filter(Boolean))
            } else {
              onChange(e.target.value.trim())
            }
          }}
          disabled={disabled}
          autoComplete="off"
        />
        <p className={styles.hint}>
          Couldn't load the term list. Enter the Canvas term ID{multiple ? 's, separated by commas' : ''} instead.
        </p>
      </div>
    )
  }

  // Only the first load blocks the picker; on an account change the old list
  // stays usable until the new one arrives (and then drops picks it lacks).
  const loading = status === 'loading'
  const labels = termLabels(terms)

  if (!multiple) {
    let placeholder = emptyOption || 'Select a term…'
    if (loading) placeholder = 'Loading terms…'
    else if (terms.length === 0 && !emptyOption) placeholder = 'No terms found'
    return (
      <select
        id={id}
        className={inputClass}
        value={loading ? '' : value}
        onChange={e => onChange(e.target.value)}
        disabled={disabled || loading}
      >
        <option value="">{placeholder}</option>
        {terms.map(t => (
          <option key={t.id} value={String(t.id)}>{labels[String(t.id)]}</option>
        ))}
      </select>
    )
  }

  const picked = (value || []).map(String)
  const remaining = terms.filter(t => !picked.includes(String(t.id)))

  return (
    <div className={styles.wrap}>
      <select
        id={id}
        className={inputClass}
        value=""
        onChange={e => {
          if (e.target.value) onChange([...picked, e.target.value])
        }}
        disabled={disabled || loading}
      >
        <option value="">
          {loading ? 'Loading terms…' : remaining.length === 0 && terms.length > 0 ? 'All terms added' : 'Add a term…'}
        </option>
        {remaining.map(t => (
          <option key={t.id} value={String(t.id)}>{labels[String(t.id)]}</option>
        ))}
      </select>
      {picked.length > 0 && (
        <ul className={styles.chips} aria-label="Selected terms">
          {picked.map(tid => {
            const label = labels[tid] || `Term ${tid}`
            return (
              <li key={tid} className={styles.chip}>
                <span>{label}</span>
                <button
                  type="button"
                  className={styles.remove}
                  onClick={() => onChange(picked.filter(x => x !== tid))}
                  disabled={disabled}
                  aria-label={`Remove ${label}`}
                >
                  ×
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
