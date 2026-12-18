/**
 * Results table for a finished run: one row and CSV link per segment, plus a
 * changes file per segment when an earlier run of the same term exists.
 */
import styles from './SegmentList.module.css'

const SEGMENT_DESCRIPTIONS = {
  grad_ol_one: 'Graduate courses, first 8-week session (-OL-1)',
  grad_ol_two: 'Graduate courses, second 8-week session (-OL-2)',
  undergrad_ol_one: 'Undergraduate courses, first 8-week session (-OL-1)',
  undergrad_ol_two: 'Undergraduate courses, second 8-week session (-OL-2)',
  ol_long: 'All long-semester courses, grad and undergrad combined',
}

/** Formats the earlier run's ISO start time for the comparison note. */
function formatRunTime(iso) {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

/**
 * Lists each segment's label, description, course count and download link.
 * `comparedWith` is the earlier run of this term the changes are measured
 * against (`{ run_at }`), or null on a term's first run, when there are no
 * changes files.
 */
export default function SegmentList({ segments, segmentDownloadUrl, segmentChangesUrl, comparedWith, onReset }) {
  const totalCourses = segments.reduce((sum, s) => sum + s.count, 0)

  return (
    <div className={styles.container}>
      <div className={styles.toolbar}>
        <div className={styles.toolbarLeft}>
          <span className={styles.count}>
            {segments.length} segment{segments.length === 1 ? '' : 's'} · {totalCourses.toLocaleString()} course{totalCourses === 1 ? '' : 's'} total
          </span>
          <span className={styles.dim}>
            {comparedWith
              ? `Changes are since the previous run of this term (${formatRunTime(comparedWith.run_at)}).`
              : 'First run of this term: no changes files yet.'}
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
              <th className={styles.th} style={{ minWidth: 200 }}>Changes since last run</th>
            </tr>
          </thead>
          <tbody>
            {segments.length === 0 ? (
              <tr>
                <td colSpan={5} className={styles.empty}>No segments were produced.</td>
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
                <td className={styles.td}>
                  {seg.added == null ? (
                    <span className={styles.dash}>—</span>
                  ) : (
                    <span className={styles.changes}>
                      <span className={styles.dim} aria-label={`${seg.added} added, ${seg.removed} removed`}>
                        +{seg.added} / −{seg.removed}
                      </span>
                      <a
                        className={styles.download}
                        href={segmentChangesUrl(seg.label)}
                        download
                      >
                        ↓ Changes
                      </a>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
