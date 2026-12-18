/**
 * Activity page (/activity): who did what in the dashboard, newest first.
 *
 * Reads the shell's activity log: /api/activity (filtered, paged),
 * /api/activity/filters (users and tools for the dropdowns) and
 * /api/activity/export (the same filters as CSV). The backend logs every
 * run started or cancelled, every upload, delete and download, and how each
 * run ended; entries are kept for a year. See api/activity.py.
 */
import { useState, useEffect, useMemo, useCallback } from 'react'
import { membersByKey, useDirectory } from '../directory.js'
import styles from './ActivityPage.module.css'

const PAGE_SIZE = 100

const OUTCOMES = [
  { value: '',          label: 'Any outcome' },
  { value: 'ok',        label: 'OK' },
  { value: 'failed',    label: 'Failed' },
  { value: 'cancelled', label: 'Cancelled' },
]

const OUTCOME_LABELS = { ok: 'OK', failed: 'Failed', cancelled: 'Cancelled' }

/** Names for log "tools" that aren't dashboard tools (shell routes). */
const SHELL_LABELS = {
  cache: 'Cache', terms: 'Terms', activity: 'Activity', permissions: 'Permissions', directory: 'AD group',
}

/** "EXAMPLE\\jdoe" -> "jdoe": the domain is the same for everyone. */
export function shortUser(user) {
  if (!user) return '—'
  const i = user.lastIndexOf('\\')
  return i >= 0 ? user.slice(i + 1) : user
}

/** 420 -> "0.4 s", 75000 -> "1 min 15 s". */
export function formatDuration(ms) {
  if (ms === null || ms === undefined) return ''
  if (ms < 60000) return `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`
  const minutes = Math.floor(ms / 60000)
  const seconds = Math.round((ms % 60000) / 1000)
  return seconds ? `${minutes} min ${seconds} s` : `${minutes} min`
}

/** Stored UTC time -> the viewer's local date and time. */
function formatWhen(iso) {
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', second: '2-digit',
  })
}

/** A local date ("2026-12-07") -> ISO time of local midnight that day, plus `days`. */
function localMidnight(date, days = 0) {
  const [y, m, d] = date.split('-').map(Number)
  return new Date(y, m - 1, d + days).toISOString()
}

/**
 * Query parameters for the current filters. The "to" date is inclusive on
 * the page, so the request asks for everything before the next midnight.
 */
export function buildParams({ user, tool, outcome, from, to, search }) {
  const params = new URLSearchParams()
  if (user)    params.set('user', user)
  if (tool)    params.set('tool', tool)
  if (outcome) params.set('outcome', outcome)
  if (from)    params.set('since', localMidnight(from))
  if (to)      params.set('until', localMidnight(to, 1))
  if (search.trim()) params.set('q', search.trim())
  return params
}

/** Wait until `value` stops changing for `delay` ms (search box). */
function useDebounced(value, delay = 300) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return settled
}

/** Filters, table and paging for the activity log; `tools` maps slugs to labels. */
export default function ActivityPage({ tools = [] }) {
  const [user, setUser]       = useState('')
  const [tool, setTool]       = useState('')
  const [outcome, setOutcome] = useState('')
  const [from, setFrom]       = useState('')
  const [to, setTo]           = useState('')
  const [search, setSearch]   = useState('')
  const settledSearch = useDebounced(search)

  const [options, setOptions] = useState({ users: [], tools: [] })
  const [directory] = useDirectory()
  const [rows, setRows]       = useState([])
  const [total, setTotal]     = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError]     = useState(null)
  const [reloadKey, setReloadKey] = useState(0)

  const toolLabel = useMemo(() => {
    const labels = Object.fromEntries(tools.map(t => [t.slug, t.label]))
    return slug => labels[slug] || SHELL_LABELS[slug] || slug || '—'
  }, [tools])

  const params = useMemo(
    () => buildParams({ user, tool, outcome, from, to, search: settledSearch }),
    [user, tool, outcome, from, to, settledSearch],
  )

  /** Fetch one page; `append` adds it below the rows already shown. */
  const fetchPage = useCallback(async (offset, append) => {
    setLoading(true)
    try {
      const page = new URLSearchParams(params)
      page.set('limit', PAGE_SIZE)
      page.set('offset', offset)
      const res = await fetch(`/api/activity?${page}`)
      if (!res.ok) throw new Error('Could not load the activity log.')
      const data = await res.json()
      const pageRows = data.rows || []
      setRows(prev => (append ? [...prev, ...pageRows] : pageRows))
      setTotal(data.total || 0)
      setError(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [params])

  useEffect(() => { fetchPage(0, false) }, [fetchPage, reloadKey])

  useEffect(() => {
    fetch('/api/activity/filters')
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (data) setOptions({ users: data.users || [], tools: data.tools || [] }) })
      .catch(() => {})
  }, [reloadKey])

  // The person filter offers everyone in the AD group (once loaded on the
  // Permissions page) as well as everyone in the log, by display name.
  const members = useMemo(() => membersByKey(directory), [directory])
  const personName = u => members.get((u || '').toLowerCase())?.display_name || shortUser(u)
  const byKey = new Map(directory.members.map(m => [m.name.toLowerCase(), m.name]))
  options.users.forEach(u => byKey.set(u.toLowerCase(), u))   // the log's spelling wins
  const people = [...byKey.values()].sort((x, y) => personName(x).localeCompare(personName(y)))

  const filtered = Boolean(user || tool || outcome || from || to || search.trim())

  function clearFilters() {
    setUser(''); setTool(''); setOutcome(''); setFrom(''); setTo(''); setSearch('')
  }

  return (
    <div className={styles.page}>
      <header className={styles.intro}>
        <h2 className={styles.title}>Activity</h2>
        <p className={styles.lead}>
          Who did what in the dashboard: every run started or cancelled, every upload, delete
          and download, and how each run ended. Entries are kept for a year. Checking on a
          run's progress isn't listed.
        </p>
      </header>

      <div className={styles.filters} role="search">
        <label className={styles.field}>
          <span>Person</span>
          <select value={user} onChange={e => setUser(e.target.value)}>
            <option value="">Everyone</option>
            {people.map(u => <option key={u} value={u}>{personName(u)}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>Tool</span>
          <select value={tool} onChange={e => setTool(e.target.value)}>
            <option value="">All tools</option>
            {[...options.tools]
              .sort((a, b) => toolLabel(a).localeCompare(toolLabel(b)))
              .map(t => <option key={t} value={t}>{toolLabel(t)}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>Outcome</span>
          <select value={outcome} onChange={e => setOutcome(e.target.value)}>
            {OUTCOMES.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>From</span>
          <input type="date" value={from} max={to || undefined} onChange={e => setFrom(e.target.value)} />
        </label>
        <label className={styles.field}>
          <span>To</span>
          <input type="date" value={to} min={from || undefined} onChange={e => setTo(e.target.value)} />
        </label>
        <label className={`${styles.field} ${styles.searchField}`}>
          <span>Search</span>
          <input
            type="search"
            value={search}
            placeholder="Course, term, file name…"
            onChange={e => setSearch(e.target.value)}
          />
        </label>
      </div>

      <div className={styles.toolbar}>
        <span className={styles.count} aria-live="polite">
          {loading && rows.length === 0
            ? 'Loading…'
            : `${total.toLocaleString()} ${total === 1 ? 'entry' : 'entries'}`}
        </span>
        <div className={styles.actions}>
          {filtered && (
            <button type="button" className={styles.linkBtn} onClick={clearFilters}>
              Clear filters
            </button>
          )}
          <button type="button" className={styles.btn} onClick={() => setReloadKey(k => k + 1)}>
            ↻ Refresh
          </button>
          <a className={styles.btn} href={`/api/activity/export?${params}`} download>
            Download CSV
          </a>
        </div>
      </div>

      {error && (
        <div className={styles.error} role="alert">
          {error}{' '}
          <button type="button" className={styles.linkBtn} onClick={() => setReloadKey(k => k + 1)}>
            Retry
          </button>
        </div>
      )}

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">Person</th>
              <th scope="col">Tool</th>
              <th scope="col">Action</th>
              <th scope="col">Outcome</th>
              <th scope="col" className={styles.num}>Took</th>
              <th scope="col">Details</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(row => (
              <tr key={row.id} className={row.kind === 'job' ? styles.jobRow : undefined}>
                <td className={styles.when}>{formatWhen(row.at)}</td>
                <td title={row.user || 'No signed-in user (local or unknown)'}>{row.user ? personName(row.user) : '—'}</td>
                <td>{toolLabel(row.tool)}</td>
                <td title={row.path || undefined}>{row.action}</td>
                <td>
                  <span className={`${styles.badge} ${styles[row.outcome] || ''}`}>
                    {OUTCOME_LABELS[row.outcome] || row.outcome}
                    {row.status && row.outcome === 'failed' ? ` (${row.status})` : ''}
                  </span>
                </td>
                <td className={styles.num}>{formatDuration(row.duration_ms)}</td>
                <td className={styles.detail}>
                  {row.detail && <span title={row.detail}>{row.detail}</span>}
                </td>
              </tr>
            ))}
            {!loading && rows.length === 0 && !error && (
              <tr>
                <td colSpan={7} className={styles.empty}>
                  {filtered ? 'Nothing matches these filters.' : 'No activity recorded yet.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {rows.length < total && (
        <button
          type="button"
          className={`${styles.btn} ${styles.more}`}
          onClick={() => fetchPage(rows.length, true)}
          disabled={loading}
        >
          {loading ? 'Loading…' : `Show more (${(total - rows.length).toLocaleString()} left)`}
        </button>
      )}
    </div>
  )
}
