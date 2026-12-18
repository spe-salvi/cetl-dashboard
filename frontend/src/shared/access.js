/**
 * What the signed-in person may see, from GET /api/me:
 *   { user, admin, enforced, tools }  (tools: slugs, or null for every tool)
 *
 * The backend enforces the same rules (api/permissions.py); these only
 * decide what the page shows. Until /api/me answers, or if it fails,
 * `me` is null and everything is shown, as before permissions existed.
 */

/** May this person use the tool with this slug? */
export function canUseTool(me, slug) {
  if (!me || !me.enforced || me.admin) return true
  return !Array.isArray(me.tools) || me.tools.includes(slug)
}

/** The Activity page: everyone until permissions are enforced, then admins only. */
export function canSeeActivity(me) {
  return !me || !me.enforced || Boolean(me.admin)
}

/** Clearing the shared cache: everyone until permissions are enforced, then admins only. */
export function canClearCache(me) {
  return canSeeActivity(me)
}

/** The Permissions page: admins only, always. */
export function canManagePermissions(me) {
  return Boolean(me && me.admin)
}
