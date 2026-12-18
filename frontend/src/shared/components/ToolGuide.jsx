import { useState } from 'react'
import { Link } from 'react-router-dom'
import { TOOL_INFO, groupTools, roleOfTool } from '../../toolCatalog.js'
import styles from './ToolGuide.module.css'

/** Lower-cased text of everything a search should match for one tool. */
function searchText(tool, roles) {
  const info = TOOL_INFO[tool.slug] || {}
  return [tool.label, info.summary, info.when, info.needs, info.changes, roleOfTool(tool.slug, roles)]
    .join(' ').toLowerCase()
}

/** One tool's entry: title linking to the tool, then what / when / needs (and, for writers, changes / undo). */
function ToolEntry({ tool, usedBy }) {
  const info = TOOL_INFO[tool.slug] || {}
  const badge = info.changesCanvas
    ? { text: 'Changes Canvas', cls: styles.badgeWrite }
    : tool.slug === 'pdf_to_docx'
      ? { text: 'No Canvas', cls: styles.badgeRead }
      : { text: 'Read-only', cls: styles.badgeRead }
  return (
    <article className={styles.entry} aria-labelledby={`guide-${tool.slug}`}>
      <header className={styles.entryHeader}>
        <h4 id={`guide-${tool.slug}`} className={styles.entryTitle}>
          <Link to={tool.path}>{tool.label}</Link>
        </h4>
        <span className={`${styles.badge} ${badge.cls}`}>{badge.text}</span>
      </header>
      <dl className={styles.facts}>
        {usedBy && (
          <>
            <dt>Used by</dt>
            <dd>{usedBy}</dd>
          </>
        )}
        <dt>What it does</dt>
        <dd>{info.summary}</dd>
        <dt>When to run it</dt>
        <dd>{info.when}</dd>
        <dt>What you need</dt>
        <dd>{info.needs}</dd>
        {info.note && (
          <>
            <dt>Good to know</dt>
            <dd className={styles.note}>{info.note}</dd>
          </>
        )}
        {info.changes && (
          <>
            <dt>What a real run changes</dt>
            <dd>{info.changes}</dd>
            <dt>Undo</dt>
            <dd>{info.undo}</dd>
          </>
        )}
      </dl>
    </article>
  )
}

/**
 * The Tool Guide page: every tool, grouped by role (from the Permissions
 * page), with a plain-language description from toolCatalog.js, and a
 * filter box.
 */
export default function ToolGuide({ tools, roles = [] }) {
  const [query, setQuery] = useState('')
  const q = query.trim().toLowerCase()
  const sections = groupTools(tools, roles)
    .map(s => ({ ...s, tools: q ? s.tools.filter(t => searchText(t, roles).includes(q)) : s.tools }))
    .filter(s => s.tools.length > 0)

  return (
    <div className={styles.guide}>
      <header className={styles.intro}>
        <h2 className={styles.title}>Tool Guide</h2>
        <p className={styles.lead}>
          What each tool does, when to run it and what you need, grouped by the role that uses it. Tools in{' '}
          <strong>Changes Canvas</strong> create, change or delete things in Canvas: run their
          preview or dry run first. Each tool&rsquo;s page has the full details, and its README in the
          code has more.
        </p>
        <label className={styles.filter}>
          <span>Find a tool</span>
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="e.g. grades, LockDown, portfolio"
          />
        </label>
      </header>

      {sections.length === 0 && <p className={styles.empty}>No tool matches &ldquo;{query}&rdquo;.</p>}

      {sections.map(section => (
        <section
          key={section.id}
          className={`${styles.section} ${section.warning ? styles.warningSection : ''}`}
          aria-labelledby={`guide-section-${section.id}`}
        >
          <h3 id={`guide-section-${section.id}`} className={styles.sectionTitle}>
            {section.warning && <span aria-hidden="true">⚠ </span>}
            {section.title}
          </h3>
          {section.description && <p className={styles.sectionDesc}>{section.description}</p>}
          <div className={styles.entries}>
            {section.tools.map(t => (
              <ToolEntry key={t.slug} tool={t} usedBy={roleOfTool(t.slug, roles)} />
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}
