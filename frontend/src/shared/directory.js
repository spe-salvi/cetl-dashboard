/**
 * The dashboard's AD group (GET /api/directory; see api/directory.py):
 * `{ group, synced_at, members: [{ name, display_name }] }`, where `group`
 * is null when DASHBOARD_AD_GROUP isn't set and `members` is empty until an
 * admin loads the group on the Permissions page.
 */
import { useEffect, useState } from 'react'

export const EMPTY_DIRECTORY = { group: null, synced_at: null, members: [] }

/** The last loaded group members; EMPTY_DIRECTORY until loaded or if the request fails. */
export function useDirectory() {
  const [directory, setDirectory] = useState(EMPTY_DIRECTORY)
  useEffect(() => {
    let live = true
    fetch('/api/directory')
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (live && data && Array.isArray(data.members)) setDirectory(data) })
      .catch(() => {})
    return () => { live = false }
  }, [])
  return [directory, setDirectory]
}

/** Lower-cased sign-in name -> member, for matching names however they're cased. */
export function membersByKey(directory) {
  return new Map((directory?.members || []).map(m => [m.name.toLowerCase(), m]))
}
