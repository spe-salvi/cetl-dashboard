import { Link } from 'react-router-dom'
import styles from './NoAccess.module.css'

/** Shown instead of a page the signed-in person may not use. */
export default function NoAccess({ what = 'this page', adminOnly = false }) {
  return (
    <div className={styles.box} role="alert">
      <h2 className={styles.title}>No access</h2>
      <p>
        {adminOnly
          ? <>Only dashboard admins can open {what}.</>
          : <>You don&rsquo;t have access to {what}. Ask a dashboard admin to give you a role that includes it.</>}
      </p>
      <p><Link to="/">Back to the home page</Link></p>
    </div>
  )
}
