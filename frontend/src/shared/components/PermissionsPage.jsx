/**
 * Permissions page (/permissions, admins only): who may use which tools.
 *
 * Roles are named sets of tools; people get roles. Each tool belongs to at
 * most one role (picked in the Tools table), and the home page, sidebar and
 * Tool Guide group the tools by these roles. A role marked "Admin" gives
 * every tool plus this page and Activity. Nothing applies until
 * "Enforce permissions" is on; until then everyone can use every tool.
 * Everything is saved together with one PUT /api/permissions, which the
 * backend refuses if someone else saved first (409) or if the change is
 * invalid or would remove your own admin access (422). See
 * api/permissions.py.
 *
 * People are typed in (the box suggests names from the activity log and
 * the dashboard's AD group). When the AD group has been read (GET
 * /api/directory, see api/directory.py), display names show beside sign-in
 * names and listed people no longer in the group are flagged.
 */
import { useState, useEffect, useMemo, useCallback } from 'react'
import { TOOL_INFO } from '../../toolCatalog.js'
import { membersByKey, useDirectory } from '../directory.js'
import styles from './PermissionsPage.module.css'

/** "Kathy's tools" -> "kathy-s-tools", unique among `taken`. */
export function roleIdFor(name, taken) {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'role'
  let id = base
  for (let n = 2; taken.includes(id); n += 1) id = `${base}-${n}`
  return id
}

/** Role ids in the order a tool's owner is picked: non-admin roles first, then by name. */
function ownerOrder(roles) {
  return Object.keys(roles).sort((a, b) =>
    (roles[a].admin - roles[b].admin) || roles[a].name.localeCompare(roles[b].name))
}

/** Tools listed in more than one role (only an older saved file can have them). */
export function sharedTools(roles) {
  const count = {}
  Object.values(roles).forEach(r => r.tools.forEach(t => { count[t] = (count[t] || 0) + 1 }))
  return Object.keys(count).filter(t => count[t] > 1).sort()
}

/**
 * The editable part of the server's view. A tool listed in more than one
 * role is kept only in the role the home page shows it under (the same rule
 * as display_roles in api/permissions.py), so the next save settles it.
 */
function draftFrom(view) {
  const roles = JSON.parse(JSON.stringify(view.roles))
  const seen = new Set()
  ownerOrder(roles).forEach(id => {
    roles[id].tools = roles[id].tools.filter(t => !seen.has(t) && seen.add(t))
  })
  return { enforced: view.enforced, roles, users: view.users }
}

/** "EXAMPLE\\jdoe" -> "jdoe". */
function shortName(name) {
  const i = name.lastIndexOf('\\')
  return i >= 0 ? name.slice(i + 1) : name
}

export default function PermissionsPage({ tools = [] }) {
  const [view, setView]       = useState(null)   // last saved, from the server
  const [draft, setDraft]     = useState(null)   // what's on screen
  const [seenUsers, setSeenUsers] = useState([]) // from the activity log, for suggestions
  const [loadError, setLoadError] = useState(null)
  const [saveError, setSaveError] = useState(null)
  const [conflict, setConflict]   = useState(false)
  const [saving, setSaving]       = useState(false)
  const [flash, setFlash]         = useState(null)
  const [newRole, setNewRole]     = useState('')
  const [newPerson, setNewPerson] = useState('')
  const [personError, setPersonError] = useState(null)
  const [directory] = useDirectory()

  const load = useCallback(async () => {
    try {
      const res = await fetch('/api/permissions')
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.detail || 'Could not load permissions.')
      setView(data)
      setDraft(draftFrom(data))
      setLoadError(null)
      setSaveError(null)
      setConflict(false)
    } catch (e) {
      setLoadError(e.message)
    }
  }, [])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    fetch('/api/activity/filters')
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (data && Array.isArray(data.users)) setSeenUsers(data.users) })
      .catch(() => {})
  }, [])

  // Tools the backend knows, by name.
  const knownTools = useMemo(() => {
    if (!view) return []
    const known = new Set(view.tools)
    return tools.filter(t => known.has(t.slug)).sort((a, b) => a.label.localeCompare(b.label))
  }, [tools, view])

  const dirty = Boolean(view && draft && JSON.stringify(draftFrom(view)) !== JSON.stringify(draft))

  if (loadError) {
    return (
      <div className={styles.page}>
        <h2 className={styles.title}>Permissions</h2>
        <div className={styles.error} role="alert">
          {loadError}{' '}
          <button type="button" className={styles.linkBtn} onClick={load}>Retry</button>
        </div>
      </div>
    )
  }
  if (!draft) return <div className={styles.page}><p className={styles.muted}>Loading permissions…</p></div>

  const roleIds = Object.keys(draft.roles).sort((a, b) =>
    draft.roles[a].name.localeCompare(draft.roles[b].name))
  const members = membersByKey(directory)
  const displayName = key => members.get(key)?.display_name || null
  const personLabel = key => displayName(key) || shortName(draft.users[key].name)
  const userKeys = Object.keys(draft.users).sort((a, b) => personLabel(a).localeCompare(personLabel(b)))
  const bootstrapKeys = new Set(view.bootstrap_admins.map(u => u.toLowerCase()))
  const unassigned = userKeys.filter(k => draft.users[k].roles.length === 0 && !bootstrapKeys.has(k))
  const suggestions = [...new Set([...directory.members.map(m => m.name), ...seenUsers])]
    .filter(u => !draft.users[u.toLowerCase()])
  // Flag listed people who have left the group (only once the group has been loaded).
  const leftGroup = key => Boolean(directory.synced_at) && !members.has(key) && !bootstrapKeys.has(key)

  // ---- edits (all on the draft; nothing is sent until Save) ----

  const update = fn => { setDraft(d => fn(JSON.parse(JSON.stringify(d)))); setSaveError(null); setFlash(null) }

  function setRole(id, changes) {
    update(d => { Object.assign(d.roles[id], changes); return d })
  }

  /** Move a tool to one role ('' = no role: admins only). */
  function setToolRole(slug, id) {
    update(d => {
      Object.values(d.roles).forEach(r => { r.tools = r.tools.filter(t => t !== slug) })
      if (id) d.roles[id].tools = [...d.roles[id].tools, slug].sort()
      return d
    })
  }

  function ownerOf(slug) {
    return roleIds.find(id => draft.roles[id].tools.includes(slug)) || ''
  }

  function addRole(e) {
    e.preventDefault()
    const name = newRole.trim()
    if (!name) return
    update(d => {
      d.roles[roleIdFor(name, Object.keys(d.roles))] = { name, tools: [], admin: false }
      return d
    })
    setNewRole('')
  }

  function deleteRole(id) {
    update(d => {
      delete d.roles[id]
      Object.values(d.users).forEach(u => { u.roles = u.roles.filter(r => r !== id) })
      return d
    })
  }

  function addPerson(e) {
    e.preventDefault()
    const name = newPerson.trim()
    if (!name) return
    if (!name.includes('\\')) {
      setPersonError('Use the sign-in name with its domain, e.g. EXAMPLE\\jdoe (as shown on the Activity page).')
      return
    }
    const key = name.toLowerCase()
    if (draft.users[key]) { setPersonError(`${name} is already listed.`); return }
    update(d => { d.users[key] = { name, roles: [] }; return d })
    setNewPerson('')
    setPersonError(null)
  }

  function toggleUserRole(key, id) {
    update(d => {
      const set = new Set(d.users[key].roles)
      set.has(id) ? set.delete(id) : set.add(id)
      d.users[key].roles = [...set].sort()
      return d
    })
  }

  function removePerson(key) {
    update(d => { delete d.users[key]; return d })
  }

  async function save() {
    setSaving(true)
    setSaveError(null)
    try {
      const res = await fetch('/api/permissions', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: view.revision, ...draft }),
      })
      const data = await res.json().catch(() => ({}))
      if (res.status === 409) { setConflict(true); throw new Error(data.detail) }
      if (!res.ok) throw new Error(data.detail || 'Could not save permissions.')
      setView(data)
      setDraft(draftFrom(data))
      setFlash('Saved. Changes apply to each person the next time their page loads.')
    } catch (e) {
      setSaveError(e.message || 'Could not save permissions.')
    } finally {
      setSaving(false)
    }
  }

  const settled = sharedTools(view.roles)

  function accessSummary(key) {
    if (bootstrapKeys.has(key)) return 'Admin (server setting)'
    const roles = draft.users[key].roles.map(r => draft.roles[r]).filter(Boolean)
    if (roles.some(r => r.admin)) return 'Admin: every tool'
    const count = new Set(roles.flatMap(r => r.tools)).size
    return count === 0 ? 'No tools' : `${count} tool${count === 1 ? '' : 's'}`
  }

  return (
    <div className={styles.page}>
      <header className={styles.intro}>
        <h2 className={styles.title}>Permissions</h2>
        <p className={styles.lead}>
          Make <strong>roles</strong>, put each tool in one role, then give each person one or
          more roles. The home page, sidebar and Tool Guide group the tools by these roles.
          Someone who isn&rsquo;t listed, or has no roles, gets no tools once permissions are
          enforced. Every save is recorded on the Activity page.
        </p>
      </header>

      {/* ---- Enforcement ---- */}
      <section className={`${styles.card} ${draft.enforced ? styles.on : styles.off}`} aria-label="Enforcement">
        <label className={styles.switch}>
          <input
            type="checkbox"
            checked={draft.enforced}
            onChange={e => update(d => { d.enforced = e.target.checked; return d })}
          />
          <span className={styles.cardTitle}>Enforce permissions</span>
        </label>
        <p className={styles.muted}>
          {draft.enforced
            ? 'On: people can use only the tools their roles include. Activity and this page are admins only.'
            : 'Off: everyone who can sign in can use every tool, as before. Set up roles first, then turn this on.'}
        </p>
        {draft.enforced && unassigned.length > 0 && (
          <p className={styles.warn}>
            {unassigned.length === 1 ? '1 listed person has' : `${unassigned.length} listed people have`} no
            roles and will see no tools: {unassigned.map(k => shortName(draft.users[k].name)).join(', ')}.
          </p>
        )}
      </section>

      {/* ---- Roles ---- */}
      <section className={styles.section} aria-labelledby="perm-roles">
        <h3 id="perm-roles" className={styles.sectionTitle}>Roles</h3>
        {roleIds.length === 0 && <p className={styles.muted}>No roles yet. Add one below.</p>}
        <div className={styles.roles}>
          {roleIds.map(id => {
            const role = draft.roles[id]
            return (
              <article key={id} className={styles.card} aria-label={`Role ${role.name}`}>
                <div className={styles.roleHeader}>
                  <label className={styles.field}>
                    <span>Role name</span>
                    <input value={role.name} onChange={e => setRole(id, { name: e.target.value })} />
                  </label>
                  <label className={styles.check}>
                    <input
                      type="checkbox"
                      checked={role.admin}
                      onChange={e => setRole(id, { admin: e.target.checked })}
                    />
                    Admin (every tool, plus Activity and Permissions)
                  </label>
                  <button type="button" className={styles.dangerBtn} onClick={() => deleteRole(id)}>
                    Delete role
                  </button>
                </div>
                <p className={styles.muted}>
                  {role.tools.length === 0
                    ? 'No tools in this role yet.'
                    : `${role.tools.length} tool${role.tools.length === 1 ? '' : 's'}: `
                      + role.tools.map(t => tools.find(x => x.slug === t)?.label || t).join(', ')}
                  {role.admin && ' (Admins can use every tool; these are the ones shown under this role.)'}
                </p>
              </article>
            )
          })}
        </div>
        <form className={styles.addRow} onSubmit={addRole}>
          <label className={styles.field}>
            <span>New role</span>
            <input value={newRole} placeholder="e.g. Reports, Canvas changes" onChange={e => setNewRole(e.target.value)} />
          </label>
          <button type="submit" className={styles.btn} disabled={!newRole.trim()}>Add role</button>
        </form>
      </section>

      {/* ---- Tools ---- */}
      <section className={styles.section} aria-labelledby="perm-tools">
        <h3 id="perm-tools" className={styles.sectionTitle}>Tools</h3>
        <p className={styles.muted}>
          Each tool belongs to one role. People with that role can use it, and it appears under
          that role on the home page. A tool with no role is for admins only and appears
          under &ldquo;Other tools&rdquo;.
        </p>
        {settled.length > 0 && (
          <p className={styles.warn}>
            The saved permissions put {settled.length === 1 ? 'a tool' : `${settled.length} tools`} in
            more than one role ({settled.map(s => tools.find(t => t.slug === s)?.label || s).join(', ')}).
            Each is shown below in one role only; check them and save.
          </p>
        )}
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col">Tool</th>
                <th scope="col">Role</th>
              </tr>
            </thead>
            <tbody>
              {knownTools.map(t => (
                <tr key={t.slug}>
                  <th scope="row">
                    {t.label}
                    {TOOL_INFO[t.slug]?.changesCanvas && <span className={styles.muted}> (changes Canvas)</span>}
                  </th>
                  <td>
                    <select
                      value={ownerOf(t.slug)}
                      onChange={e => setToolRole(t.slug, e.target.value)}
                      aria-label={`Role for ${t.label}`}
                    >
                      <option value="">No role (admins only)</option>
                      {roleIds.map(id => <option key={id} value={id}>{draft.roles[id].name}</option>)}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* ---- People ---- */}
      <section className={styles.section} aria-labelledby="perm-people">
        <h3 id="perm-people" className={styles.sectionTitle}>People</h3>
        <div className={styles.tableWrap}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col">Person</th>
                {roleIds.map(id => <th scope="col" key={id}>{draft.roles[id].name}</th>)}
                <th scope="col">Access</th>
                <th scope="col"><span className="sr-only">Remove</span></th>
              </tr>
            </thead>
            <tbody>
              {userKeys.map(key => {
                const person = draft.users[key]
                return (
                  <tr key={key}>
                    <th scope="row" title={person.name}>
                      {displayName(key) || shortName(person.name)}
                      {displayName(key) && <span className={styles.signIn}> {shortName(person.name)}</span>}
                      {leftGroup(key) && <span className={styles.tag}>Not in the AD group</span>}
                    </th>
                    {roleIds.map(id => (
                      <td key={id} className={styles.center}>
                        <input
                          type="checkbox"
                          checked={person.roles.includes(id)}
                          onChange={() => toggleUserRole(key, id)}
                          aria-label={`${draft.roles[id].name} for ${shortName(person.name)}`}
                        />
                      </td>
                    ))}
                    <td className={styles.muted}>{accessSummary(key)}</td>
                    <td>
                      <button type="button" className={styles.linkBtn} onClick={() => removePerson(key)}>
                        Remove
                      </button>
                    </td>
                  </tr>
                )
              })}
              {userKeys.length === 0 && (
                <tr><td colSpan={roleIds.length + 3} className={styles.empty}>Nobody listed yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <form className={styles.addRow} onSubmit={addPerson}>
          <label className={styles.field}>
            <span>Add person</span>
            <input
              value={newPerson}
              list="perm-seen-users"
              placeholder="EXAMPLE\username"
              onChange={e => { setNewPerson(e.target.value); setPersonError(null) }}
            />
          </label>
          <datalist id="perm-seen-users">
            {suggestions.map(u => <option key={u} value={u} />)}
          </datalist>
          <button type="submit" className={styles.btn} disabled={!newPerson.trim()}>Add person</button>
        </form>
        {personError && <p className={styles.warn} role="alert">{personError}</p>}
      </section>

      {/* ---- Save bar ---- */}
      <div className={styles.saveBar}>
        <span className={styles.muted} aria-live="polite">
          {saving ? 'Saving…' : dirty ? 'You have unsaved changes.' : flash || 'All changes saved.'}
        </span>
        {saveError && (
          <span className={styles.saveError} role="alert">
            {saveError}{' '}
            {conflict && (
              <button type="button" className={styles.linkBtn} onClick={load}>Reload</button>
            )}
          </span>
        )}
        <div className={styles.saveActions}>
          <button type="button" className={styles.linkBtn} disabled={!dirty || saving}
                  onClick={() => { setDraft(draftFrom(view)); setSaveError(null) }}>
            Discard changes
          </button>
          <button type="button" className={styles.primaryBtn} disabled={!dirty || saving} onClick={save}>
            Save
          </button>
        </div>
      </div>
    </div>
  )
}
