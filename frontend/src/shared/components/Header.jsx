import { Link, NavLink } from 'react-router-dom'
import styles from './Header.module.css'

/**
 * Top bar: the site icon and dashboard name (linking home), and links to Home, the
 * Tool Guide, and (when this person may open them) Activity and Permissions.
 */
export default function Header({ showActivity = true, showPermissions = false }) {
  const linkClass = ({ isActive }) => `${styles.link} ${isActive ? styles.linkActive : ''}`
  return (
    <header className={styles.header}>
      <div className={styles.inner}>
        <Link to="/" className={styles.brand}>
          <img src="/favicon-192.png" alt="" className={styles.mark} width="34" height="34" />
          <span className={styles.wordmark}>
            <h1 className={styles.title}>CETL Dashboard</h1>
            <span className={styles.subtitle}>Canvas tools for the CETL team</span>
          </span>
        </Link>
        <nav className={styles.links} aria-label="Site">
          <NavLink to="/" end className={linkClass}>Home</NavLink>
          <NavLink to="/guide" className={linkClass}>Tool Guide</NavLink>
          {showActivity && <NavLink to="/activity" className={linkClass}>Activity</NavLink>}
          {showPermissions && <NavLink to="/permissions" className={linkClass}>Permissions</NavLink>}
        </nav>
      </div>
    </header>
  )
}
