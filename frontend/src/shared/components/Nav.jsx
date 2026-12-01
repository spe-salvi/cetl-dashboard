import { NavLink } from 'react-router-dom'
import styles from './Nav.module.css'

/** Sidebar: a Home link plus one link per registered tool, highlighting the current page. */
export default function Nav({ tools }) {
  return (
    <nav className={styles.nav}>
      <div className={styles.section}>
        <span className={styles.sectionLabel}>Dashboard</span>
        <NavLink
          to="/"
          end
          className={({ isActive }) =>
            `${styles.link} ${isActive ? styles.linkActive : ''}`
          }
        >
          Home
        </NavLink>
      </div>

      <div className={styles.section}>
        <span className={styles.sectionLabel}>Tools</span>
        {tools.map(t => (
          <NavLink
            key={t.slug}
            to={t.path}
            className={({ isActive }) =>
              `${styles.link} ${isActive ? styles.linkActive : ''}`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </div>
    </nav>
  )
}
