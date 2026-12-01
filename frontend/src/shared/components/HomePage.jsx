import { Link } from 'react-router-dom'
import CacheStats from './CacheStats.jsx'
import styles from './HomePage.module.css'

/** Landing page: a tile per tool (from App's registry) and the shared cache panel. */
export default function HomePage({ tools }) {
  return (
    <div className={styles.home}>
      <section className={styles.hero}>
        <h2 className={styles.heroTitle}>Welcome</h2>
        <p className={styles.heroBody}>
          Pick a tool from the sidebar to get started, or check the shared
          cache below to see what Canvas data is already resident.
        </p>
      </section>

      <section className={styles.section}>
        <h3 className={styles.sectionTitle}>Tools</h3>
        <div className={styles.tileGrid}>
          {tools.map(t => (
            <Link key={t.slug} to={t.path} className={styles.tile}>
              <span className={styles.tileLabel}>{t.label}</span>
              <span className={styles.tileArrow}>→</span>
            </Link>
          ))}
        </div>
      </section>

      <section className={styles.section}>
        <h3 className={styles.sectionTitle}>Shared cache</h3>
        <p className={styles.sectionDesc}>
          Canvas entities cached on disk. Every tool shares them, so invalidating
          one namespace forces every tool to re-fetch from Canvas next call.
        </p>
        <CacheStats />
      </section>
    </div>
  )
}
