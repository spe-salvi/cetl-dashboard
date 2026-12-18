/**
 * Shared-cache panel on the home page: shows the persistent cache's hit/miss
 * totals and one card per namespace, with a button to invalidate each.
 * Talks to the shell's /api/cache/stats and /api/cache/invalidate/{ns}.
 * `canInvalidate` false (non-admins once permissions are enforced) hides the
 * Invalidate buttons; the backend refuses the call too.
 */
import { useState, useEffect, useCallback } from 'react'
import styles from './CacheStats.module.css'

const ENTITY_LABELS = {
  terms:          { label: 'Terms',          ttl: '1 year' },
  courses:        { label: 'Courses',        ttl: '30 days' },
  quizzes:        { label: 'Quizzes',        ttl: '1 day' },
  assignments:    { label: 'Assignments',    ttl: '1 day' },
  users:          { label: 'Users',          ttl: '1 year' },
  external_tools: { label: 'External tools', ttl: '7 days' },
  sub_accounts:   { label: 'Sub-accounts',   ttl: '30 days' },
  // Tool-owned namespaces are named "<tool>:<what>".
  'accommodations_audit:lti_ids': {
    label: 'New Quiz LTI IDs', tool: 'Accommodations Audit', ttl: 'Permanent',
  },
}

/** "lti_ids" -> "Lti ids"; "accommodations_audit" -> "Accommodations audit". */
function humanize(text) {
  const words = text.replace(/_/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/**
 * Display info for a namespace: its entry in ENTITY_LABELS, or, for one
 * without a label yet, a readable version of its raw "<tool>:<what>" name.
 */
export function namespaceMeta(namespace) {
  if (ENTITY_LABELS[namespace]) return ENTITY_LABELS[namespace]
  const [first, ...rest] = namespace.split(':')
  return rest.length
    ? { label: humanize(rest.join(':')), tool: humanize(first), ttl: '' }
    : { label: humanize(namespace), ttl: '' }
}

/**
 * Load cache stats on mount and render them; each card's Invalidate button
 * expires that namespace for every tool, then reloads the stats.
 */
export default function CacheStats({ canInvalidate = true }) {
  const [namespaces, setNamespaces] = useState(null)
  const [totals, setTotals] = useState({ hits: 0, misses: 0 })
  const [loading, setLoading]     = useState(true)
  const [invalidating, setInvalidating] = useState(null)
  const [error, setError]         = useState(null)
  const [flashMsg, setFlashMsg]   = useState(null)

  /** Fetch /api/cache/stats into state; any failure becomes the error message shown instead of the cards. */
  const load = useCallback(async () => {
    try {
      setLoading(true)
      const res = await fetch('/api/cache/stats')
      if (!res.ok) throw new Error('Failed to load cache stats')
      const data = await res.json()
      setNamespaces(data.namespaces || {})
      setTotals({ hits: data.hits || 0, misses: data.misses || 0 })
      setError(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  /** POST an invalidate for one namespace, flash how many entries it expired, then reload. */
  async function invalidate(namespace) {
    setInvalidating(namespace)
    try {
      const res = await fetch(`/api/cache/invalidate/${namespace}`, { method: 'POST' })
      if (!res.ok) throw new Error('Failed to invalidate')
      const data = await res.json()
      setFlashMsg(`Invalidated ${data.invalidated} entries in ${namespaceMeta(namespace).label}.`)
      setTimeout(() => setFlashMsg(null), 3000)
      await load()
    } catch (e) {
      setError(e.message)
    } finally {
      setInvalidating(null)
    }
  }

  if (loading) return (
    <div className={styles.loading}>Loading cache stats…</div>
  )

  if (error) return (
    <div className={styles.error}>
      {error}{' '}
      <button className={styles.refreshBtn} onClick={load}>Retry</button>
    </div>
  )

  return (
    <div className={styles.container}>
      {flashMsg && (
        <div className={styles.flash}>{flashMsg}</div>
      )}

      <div className={styles.totals}>
        <span className={styles.totalItem}>
          <strong>{totals.hits.toLocaleString()}</strong> hits
        </span>
        <span className={styles.totalItem}>
          <strong>{totals.misses.toLocaleString()}</strong> misses
        </span>
      </div>

      <div className={styles.grid}>
        {namespaces && Object.entries(namespaces).map(([namespace, info]) => {
          const meta = namespaceMeta(namespace)
          const hitPct = info.total > 0
            ? Math.round(info.valid / info.total * 100)
            : 0

          return (
            <div className={styles.card} key={namespace}>
              <div className={styles.cardHeader}>
                <span className={styles.entityLabel} title={namespace}>{meta.label}</span>
                {meta.ttl && <span className={styles.ttlBadge}>TTL: {meta.ttl}</span>}
              </div>
              {meta.tool && <div className={styles.toolName}>{meta.tool}</div>}

              <div className={styles.stats}>
                <div className={styles.stat}>
                  <span className={styles.statVal}>{info.total.toLocaleString()}</span>
                  <span className={styles.statKey}>total</span>
                </div>
                <div className={styles.stat}>
                  <span className={`${styles.statVal} ${styles.valid}`}>
                    {info.valid.toLocaleString()}
                  </span>
                  <span className={styles.statKey}>valid</span>
                </div>
                <div className={styles.stat}>
                  <span className={`${styles.statVal} ${info.expired > 0 ? styles.expired : ''}`}>
                    {info.expired.toLocaleString()}
                  </span>
                  <span className={styles.statKey}>expired</span>
                </div>
              </div>

              {info.total > 0 && (
                <div className={styles.barRow}>
                  <div className={styles.miniTrack}>
                    <div
                      className={styles.miniFill}
                      style={{ width: `${hitPct}%` }}
                    />
                  </div>
                  <span className={styles.hitPct}>{hitPct}% valid</span>
                </div>
              )}

              {canInvalidate && (
                <button
                  className={styles.invalidateBtn}
                  onClick={() => invalidate(namespace)}
                  disabled={invalidating === namespace || info.total === 0}
                >
                  {invalidating === namespace ? 'Clearing…' : 'Invalidate'}
                </button>
              )}
            </div>
          )
        })}
      </div>

      <button className={styles.refreshBtn} onClick={load}>
        ↻ Refresh
      </button>
    </div>
  )
}
