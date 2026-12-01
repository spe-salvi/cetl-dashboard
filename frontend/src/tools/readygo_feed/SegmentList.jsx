/** Results table for a finished run: one row and CSV link per segment. */
import styles from './SegmentList.module.css'

const SEGMENT_DESCRIPTIONS = {
  grad_ol_one: 'Graduate courses, first 8-week session (-OL-1)',
  grad_ol_two: 'Graduate courses, second 8-week session (-OL-2)',
  undergrad_ol_one: 'Undergraduate courses, first 8-week session (-OL-1)',
  undergrad_ol_two: 'Undergraduate courses, second 8-week session (-OL-2)',
  ol_long: 'All long-semester courses, grad and undergrad combined',
}

/** Lists each segment's label, description, course count and download link. */
export default function SegmentList({ segments, segmentDownloadUrl, onReset }) {
  const totalCourses = segments.reduce((sum, s) => sum + s.count, 0)

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <span className={styles.count}>
            {segments.length} segment{segments.length === 1 ? '' : 's'} · {totalCourses.toLocaleString()} course{totalCourses === 1 ? '' : 's'} total
          </span>
        </div>
        <div className={styles.toolbarRight}>
          <button className={styles.newAudit} onClick={onReset}>
            New run
          </button>
        </div>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th className={styles.th}>Segment</th>
              <th className={styles.th}>Description</th>
              <th className={styles.th} style={{ minWidth: 90 }}>Courses</th>
              <th className={styles.th} style={{ minWidth: 140 }}>Download</th>
            </tr>
          </thead>
          <tbody>
            {segments.length === 0 ? (
              <tr>
                <td colSpan={4} className={styles.empty}>No segments were produced.</td>
              </tr>
            ) : segments.map(seg => (
              <tr key={seg.label} className={styles.tr}>
                <td className={styles.td}><span className={styles.mono}>{seg.label}</span></td>
                <td className={styles.td}>{SEGMENT_DESCRIPTIONS[seg.label] || '—'}</td>
                <td className={styles.td}>{seg.count.toLocaleString()}</td>
                <td className={styles.td}>
                  <a
                    className={styles.download}
                    href={segmentDownloadUrl(seg.label)}
                    download
                  >
                    ↓ CSV
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
