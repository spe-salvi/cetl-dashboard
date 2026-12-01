import { useEffect, useState } from 'react'
import styles from './DemoBanner.module.css'

/**
 * Ask the backend whether it's running in demo mode (DEMO_MODE=1).
 * Returns the /api/demo payload when it is, otherwise null (including when
 * the request fails), so callers can simply check for truthiness.
 */
export function useDemoInfo() {
  const [info, setInfo] = useState(null)
  useEffect(() => {
    let cancelled = false
    fetch('/api/demo')
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (!cancelled && data && data.demo === true) setInfo(data) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [])
  return info
}

/** Strip under the header: this is a demo with made-up data, plus the sample files to upload. */
export default function DemoBanner({ info }) {
  const [open, setOpen] = useState(false)
  if (!info) return null
  const samples = info.samples || []
  return (
    <div className={styles.banner} role="note" aria-label="Demo mode">
      <div className={styles.inner}>
        <p className={styles.text}>
          <strong>Demo mode.</strong> Every tool runs against a built-in fake Canvas with a made-up
          university. Nothing here is real, and changes reset when the server restarts.
        </p>
        {samples.length > 0 && (
          <button type="button" className={styles.toggle} onClick={() => setOpen(o => !o)} aria-expanded={open}>
            {open ? 'Hide sample files' : 'Sample files to upload'}
          </button>
        )}
      </div>
      {open && (
        <ul className={styles.samples}>
          {samples.map(s => (
            <li key={s.name}>
              <a href={s.url} download>{s.name}</a> <span className={styles.muted}>{s.description}</span>
            </li>
          ))}
          <li className={styles.muted}>Course Content Downloader's ZIP password is <code>demo</code>.</li>
        </ul>
      )}
    </div>
  )
}

/** Shown above a tool page when that tool can't run in demo mode. */
export function DemoUnavailable({ reason }) {
  if (!reason) return null
  return (
    <div className={styles.unavailable} role="alert">
      <strong>Not available in the demo.</strong> {reason} You can still look around the page.
    </div>
  )
}
