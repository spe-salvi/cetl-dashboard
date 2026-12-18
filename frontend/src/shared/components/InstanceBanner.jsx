import styles from './InstanceBanner.module.css'

/**
 * Says which Canvas a run used when it wasn't live (Beta or Test), so its
 * results and changes aren't mistaken for live ones. Nothing for Live.
 */
export default function InstanceBanner({ instance }) {
  if (!instance || instance.key === 'live') return null
  return (
    <p className={styles.banner} role="note">
      <strong>Canvas {instance.label}</strong>{instance.host ? ` (${instance.host})` : ''}, not live.
      {' '}It is a copy of live from its last refresh, and changes made there never reach live
      Canvas.
    </p>
  )
}
