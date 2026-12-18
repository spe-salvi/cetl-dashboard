import { canUseTool, canSeeActivity, canManagePermissions, canClearCache } from './access.js'

const staff = { user: 'F\\jdoe', admin: false, enforced: true, tools: ['canvas_tab_auditor'] }

describe('access', () => {
  /** Until /api/me answers (or if it fails), show everything; the backend still checks. */
  it('shows everything when me is unknown or permissions are off', () => {
    expect(canUseTool(null, 'delete_inactive')).toBe(true)
    expect(canUseTool({ ...staff, enforced: false }, 'delete_inactive')).toBe(true)
    expect(canSeeActivity(null)).toBe(true)
    expect(canSeeActivity({ ...staff, enforced: false })).toBe(true)
  })

  it('limits tools to the granted list once enforced', () => {
    expect(canUseTool(staff, 'canvas_tab_auditor')).toBe(true)
    expect(canUseTool(staff, 'delete_inactive')).toBe(false)
    expect(canUseTool({ ...staff, tools: [] }, 'canvas_tab_auditor')).toBe(false)
  })

  it('gives admins everything', () => {
    const admin = { ...staff, admin: true, tools: null }
    expect(canUseTool(admin, 'delete_inactive')).toBe(true)
    expect(canSeeActivity(admin)).toBe(true)
    expect(canManagePermissions(admin)).toBe(true)
  })

  it('keeps Activity, Permissions and cache clearing from non-admins', () => {
    expect(canSeeActivity(staff)).toBe(false)
    expect(canClearCache(staff)).toBe(false)
    expect(canClearCache({ ...staff, enforced: false })).toBe(true)
    expect(canClearCache({ ...staff, admin: true })).toBe(true)
    expect(canManagePermissions(staff)).toBe(false)
    expect(canManagePermissions({ ...staff, enforced: false })).toBe(false)
    expect(canManagePermissions(null)).toBe(false)
  })
})
