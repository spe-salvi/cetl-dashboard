import { NavLink } from 'react-router-dom'
import { TOOL_INFO, groupTools, initials, roleOfTool } from '../../toolCatalog.js'
import styles from './Nav.module.css'

/**
 * Sidebar on tool pages: the tools grouped by role (from the Permissions
 * page; see groupTools in toolCatalog.js), each group marked with the role's
 * initials. The tools that change Canvas come last and are set apart, each
 * naming its role. (Home and the Tool Guide are in the header.)
 */
export default function Nav({ tools, roles = [] }) {
  return (
    <nav className={styles.nav} aria-label="Tools">
      {groupTools(tools, roles).map(section => (
        <div
          key={section.id}
          className={`${styles.section} ${section.warning ? styles.warningSection : ''}`}
          role="group"
          aria-label={section.title}
        >
          <span className={styles.sectionLabel}>
            <span className={styles.badge} aria-hidden="true">
              {section.warning ? '!' : initials(section.title)}
            </span>
            {section.title}
          </span>
          {section.tools.map(t => {
            const usedBy = TOOL_INFO[t.slug]?.changesCanvas ? roleOfTool(t.slug, roles) : null
            return (
            <NavLink
              key={t.slug}
              to={t.path}
              className={({ isActive }) => `${styles.link} ${isActive ? styles.linkActive : ''}`}
            >
              {t.label}
              {usedBy && (
                // Who runs it; the Tool Guide says the same in words, so screen readers skip it here.
                <span className={styles.usedBy} aria-hidden="true">{usedBy}</span>
              )}
            </NavLink>
            )
          })}
        </div>
      ))}
    </nav>
  )
}
