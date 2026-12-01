import { Link } from 'react-router-dom'
import styles from './Header.module.css'

/** Top bar with the dashboard title, which links back to the home page. */
export default function Header() {
  return (
    <header className={styles.header}>
      <div className={styles.headerInner}>
        <Link to="/" className={styles.brand}>
          <h1 className={styles.title}>CETL Dashboard</h1>
          <span className={styles.subtitle}>Canvas LMS · CETL</span>
        </Link>
      </div>
    </header>
  )
}
