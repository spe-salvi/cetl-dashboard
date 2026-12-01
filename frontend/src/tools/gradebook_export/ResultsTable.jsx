import styles from './ResultsTable.module.css'

/** The finished run's table: one row per course with Exported/Failed and Canvas's error text, plus the download button. */
export default function ResultsTable({ courses, downloadUrl, onReset }) {
  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <h3 className={styles.title}>Course results ({courses.length})</h3>
        <div className={styles.headerActions}>
          {downloadUrl && (
            <a className={styles.downloadBtn} href={downloadUrl} download>
              ↓ Download archive
            </a>
          )}
          <button className={styles.resetBtn} onClick={onReset}>Start new run</button>
        </div>
      </div>

      {courses.length === 0 ? (
        <p className={styles.empty}>No courses were found for this term.</p>
      ) : (
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Course</th>
                <th>Code</th>
                <th>Status</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {courses.map(c => (
                <tr key={c.course_id}>
                  <td>{c.course_name}</td>
                  <td className={styles.mono}>{c.course_code}</td>
                  <td>
                    <span className={c.succeeded ? styles.ok : styles.fail}>
                      {c.succeeded ? 'Exported' : 'Failed'}
                    </span>
                  </td>
                  <td className={styles.detail}>{c.error || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
