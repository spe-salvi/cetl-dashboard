import { useState } from 'react'
import { Link } from 'react-router-dom'
import { TOOL_INFO, groupTools, initials, roleOfTool } from '../../toolCatalog.js'
import CacheStats from './CacheStats.jsx'
import styles from './HomePage.module.css'

/** "Good morning" / "Good afternoon" / "Good evening" for the local time. */
function greeting(now = new Date()) {
  const h = now.getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

/** Does this tool match the search box? (Name, tagline, description and its role.) */
function matches(tool, q, roles) {
  if (!q) return true
  const i = TOOL_INFO[tool.slug] || {}
  return [tool.label, i.tagline, i.summary, roleOfTool(tool.slug, roles)]
    .join(' ').toLowerCase().includes(q)
}

/** One tool row: name, tagline and (for Canvas-changing tools) the role that runs it. */
function ToolRow({ tool, usedBy }) {
  const info = TOOL_INFO[tool.slug] || {}
  return (
    <Link to={tool.path} className={styles.tool}>
      <span className={styles.toolText}>
        <span className={styles.toolName}>{tool.label}</span>
        {info.tagline && <span className={styles.toolTagline}>{info.tagline}</span>}
      </span>
      {usedBy && <span className={styles.owner}>{usedBy}</span>}
      <span className={styles.arrow} aria-hidden="true">→</span>
    </Link>
  )
}

/**
 * Landing page (no sidebar): a greeting and a search box, one card per role
 * with its tools (roles from the Permissions page), the Canvas-changing tools
 * set apart, and the shared cache panel. Tool text comes from toolCatalog.js.
 */
export default function HomePage({ tools, roles = [], canClearCache = true }) {
  const [query, setQuery] = useState('')
  const q = query.trim().toLowerCase()
  const sections = groupTools(tools, roles)
    .map(s => ({ ...s, tools: s.tools.filter(t => matches(t, q, roles)) }))
    .filter(s => s.tools.length > 0)
  const people = sections.filter(s => !s.warning)
  const changes = sections.find(s => s.warning)

  return (
    <div className={styles.home}>
      <section className={styles.hero}>
        <p className={styles.eyebrow}>Center for Excellence in Teaching &amp; Learning</p>
        <h2 className={styles.heroTitle}>{greeting()}</h2>
        <p className={styles.heroBody}>
          Find a tool below, grouped by the role that uses it. New to one? The{' '}
          <Link to="/guide">Tool Guide</Link> explains what each tool does and when to run it.
        </p>
        <label className={styles.search}>
          <span className="sr-only">Search tools</span>
          <svg className={styles.searchIcon} viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="8.5" cy="8.5" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.8" />
            <path d="M13 13l4 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="Search tools: grades, LockDown, portfolio…"
          />
        </label>
      </section>

      {tools.length === 0 && (
        <p className={styles.empty}>
          You don&rsquo;t have access to any tools yet. Ask a dashboard admin to give you a role.
        </p>
      )}

      {tools.length > 0 && sections.length === 0 && (
        <p className={styles.empty}>No tool matches &ldquo;{query}&rdquo;. Try the <Link to="/guide">Tool Guide</Link>.</p>
      )}

      {people.length > 0 && (
        <div className={styles.groups}>
          {people.map(section => (
            <section key={section.id} className={styles.card} aria-labelledby={`home-${section.id}`}>
              <header className={styles.cardHeader}>
                <span className={styles.avatar} aria-hidden="true">{initials(section.title)}</span>
                <h3 id={`home-${section.id}`} className={styles.cardTitle}>{section.title}</h3>
                <span className={styles.count}>
                  {section.tools.length} {section.tools.length === 1 ? 'tool' : 'tools'}
                </span>
              </header>
              <div className={styles.toolList}>
                {section.tools.map(t => <ToolRow key={t.slug} tool={t} />)}
              </div>
            </section>
          ))}
        </div>
      )}

      {changes && (
        <section className={`${styles.card} ${styles.changes}`} aria-labelledby={`home-${changes.id}`}>
          <header className={styles.cardHeader}>
            <span className={`${styles.avatar} ${styles.avatarWarn}`} aria-hidden="true">!</span>
            <h3 id={`home-${changes.id}`} className={styles.cardTitle}>{changes.title}</h3>
            <span className={styles.count}>
              {changes.tools.length} {changes.tools.length === 1 ? 'tool' : 'tools'}
            </span>
          </header>
          {changes.description && <p className={styles.changesNote}>{changes.description}</p>}
          <div className={`${styles.toolList} ${styles.toolGrid}`}>
            {changes.tools.map(t => <ToolRow key={t.slug} tool={t} usedBy={roleOfTool(t.slug, roles)} />)}
          </div>
        </section>
      )}

      <section className={styles.system} aria-labelledby="home-cache">
        <h3 id="home-cache" className={styles.systemTitle}>Shared cache</h3>
        <p className={styles.systemDesc}>
          Canvas data the tools share, kept on disk. Invalidating a group makes every tool fetch it
          fresh from Canvas next time.
        </p>
        <CacheStats canInvalidate={canClearCache} />
      </section>
    </div>
  )
}
