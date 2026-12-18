import { useEffect, useState } from 'react'
import styles from './CanvasInstancePicker.module.css'

/**
 * The Canvas instances a tool's runs can use, from its `GET /instances`
 * (`[{key, label, host, configured}]`). Empty until loaded, and if the
 * request fails, so the form just runs on Live.
 */
export function useCanvasInstances(tool) {
  const [instances, setInstances] = useState([])
  useEffect(() => {
    let alive = true
    fetch(`/api/${tool}/instances`)
      .then(res => (res.ok ? res.json() : []))
      .then(list => { if (alive && Array.isArray(list)) setInstances(list) })
      .catch(() => {})
    return () => { alive = false }
  }, [tool])
  return instances
}

/** " on Beta" for a button label when `key` isn't Live, else ''. */
export function onInstance(instances, key) {
  if (!key || key === 'live') return ''
  return ` on ${instances.find(i => i.key === key)?.label || key}`
}

/**
 * Live / Beta / Test buttons choosing the Canvas a run uses, shown only
 * when more than one instance is offered. An exception to the dashboard's
 * "no Canvas instance choice" convention, for tools whose bulk updates
 * should be tried out first (CONVENTIONS.md).
 */
export default function CanvasInstancePicker({ id, instances, value, onChange, disabled, what = 'the update' }) {
  if (instances.length <= 1) return null
  const active = instances.find(i => i.key === value)
  return (
    <div className={styles.field}>
      <span className={styles.label} id={id}>Canvas</span>
      <div className={styles.pillRow} role="group" aria-labelledby={id}>
        {instances.map(i => (
          <button
            key={i.key}
            type="button"
            className={`${styles.pill} ${value === i.key ? styles.pillActive : ''}`}
            aria-pressed={value === i.key}
            onClick={() => onChange(i.key)}
            disabled={disabled || !i.configured}
            title={i.configured ? i.host || undefined : 'Not configured'}
          >
            {i.label}
          </button>
        ))}
      </div>
      <p className={styles.hint}>
        {value === 'live'
          ? `Live Canvas. Choose Beta or Test to try ${what} out first.`
          : `Runs against ${active?.host || value}, a copy of live from its last refresh: courses and terms made since then aren’t there.`}
      </p>
    </div>
  )
}
