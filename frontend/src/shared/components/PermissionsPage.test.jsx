import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'
import PermissionsPage, { roleIdFor, sharedTools } from './PermissionsPage.jsx'

function jsonResponse(body, status = 200) {
  return { ok: status < 400, status, json: async () => body }
}

const TOOLS = [
  { slug: 'canvas_tab_auditor', label: 'Canvas Tab Auditor', path: '/canvas_tab_auditor' },
  { slug: 'delete_inactive',    label: 'Delete Inactive Enrollments', path: '/delete_inactive' },
]

function view(overrides = {}) {
  return {
    revision: 4,
    enforced: false,
    roles: { reports: { name: 'Reports', tools: ['canvas_tab_auditor'], admin: false } },
    users: { 'example\\jdoe': { name: 'EXAMPLE\\jdoe', roles: ['reports'] } },
    tools: ['canvas_tab_auditor', 'delete_inactive'],
    bootstrap_admins: ['EXAMPLE\\JAdmin'],
    ...overrides,
  }
}

/**
 * GET /api/permissions -> `loaded`; /api/activity/filters -> seen users;
 * PUT /api/permissions -> `onSave(body)` (a response).
 */
const NO_DIRECTORY = { group: null, synced_at: null, members: [] }

function mockApi({ loaded = view(), onSave, directory = NO_DIRECTORY } = {}) {
  global.fetch = vi.fn((url, init = {}) => {
    if (url === '/api/directory') return Promise.resolve(jsonResponse(directory))
    if (url === '/api/activity/filters') {
      return Promise.resolve(jsonResponse({ users: ['EXAMPLE\\jdoe', 'EXAMPLE\\abe'], tools: [] }))
    }
    if (url === '/api/permissions' && init.method === 'PUT') {
      return Promise.resolve(onSave(JSON.parse(init.body)))
    }
    return Promise.resolve(loaded instanceof Function ? loaded() : jsonResponse(loaded))
  })
}

function savedBody() {
  const call = fetch.mock.calls.find(([, init]) => init && init.method === 'PUT')
  return JSON.parse(call[1].body)
}

describe('PermissionsPage', () => {
  it('shows roles, people and their access', async () => {
    mockApi()
    render(<PermissionsPage tools={TOOLS} />)
    expect(await screen.findByRole('article', { name: 'Role Reports' })).toBeInTheDocument()
    expect(screen.getByLabelText('Role for Canvas Tab Auditor')).toHaveValue('reports')
    expect(screen.getByLabelText('Role for Delete Inactive Enrollments')).toHaveValue('')
    expect(screen.getByRole('article', { name: 'Role Reports' })).toHaveTextContent('1 tool: Canvas Tab Auditor')
    const row = screen.getByRole('row', { name: /jdoe/ })
    expect(within(row).getByLabelText('Reports for jdoe')).toBeChecked()
    expect(within(row).getByText('1 tool')).toBeInTheDocument()
    expect(screen.queryByText(/Always admins/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Enforce permissions')).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  /** Edits stay on the page until Save, which sends everything with the loaded revision. */
  it('adds a role and a person, then saves it all at once', async () => {
    mockApi({ onSave: body => jsonResponse({ ...view(), ...body, revision: 5 }) })
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })

    await user.type(screen.getByLabelText('New role'), "Canvas changes")
    await user.click(screen.getByRole('button', { name: 'Add role' }))
    await user.selectOptions(screen.getByLabelText('Role for Delete Inactive Enrollments'), 'canvas-changes')

    await user.type(screen.getByLabelText('Add person'), 'EXAMPLE\\abe')
    await user.click(screen.getByRole('button', { name: 'Add person' }))
    await user.click(screen.getByLabelText('Canvas changes for abe'))
    await user.click(screen.getByLabelText('Enforce permissions'))

    expect(screen.getByText('You have unsaved changes.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText(/^Saved\./)).toBeInTheDocument()
    const body = savedBody()
    expect(body.revision).toBe(4)
    expect(body.enforced).toBe(true)
    expect(body.roles['canvas-changes']).toEqual({ name: 'Canvas changes', tools: ['delete_inactive'], admin: false })
    expect(body.users['example\\abe']).toEqual({ name: 'EXAMPLE\\abe', roles: ['canvas-changes'] })
  })

  /** Picking a role for a tool takes it out of the role it was in. */
  it('keeps each tool in one role', async () => {
    mockApi({ onSave: body => jsonResponse({ ...view(), ...body, revision: 5 }) })
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.type(screen.getByLabelText('New role'), 'Audits')
    await user.click(screen.getByRole('button', { name: 'Add role' }))
    await user.selectOptions(screen.getByLabelText('Role for Canvas Tab Auditor'), 'audits')
    expect(screen.getByRole('article', { name: 'Role Reports' })).toHaveTextContent('No tools in this role yet.')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText(/^Saved\./)
    expect(savedBody().roles.reports.tools).toEqual([])
    expect(savedBody().roles.audits.tools).toEqual(['canvas_tab_auditor'])
  })

  /** An older saved file may list a tool in two roles: show it in one (non-admin first) and say so. */
  it('settles a tool saved in two roles', async () => {
    const roles = {
      reports: { name: 'Reports', tools: ['canvas_tab_auditor'], admin: false },
      admins:  { name: 'Admins',  tools: ['canvas_tab_auditor'], admin: true },
    }
    mockApi({ loaded: view({ roles }) })
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    expect(screen.getByText(/in\s+more than one role \(Canvas Tab Auditor\)/)).toBeInTheDocument()
    expect(screen.getByLabelText('Role for Canvas Tab Auditor')).toHaveValue('reports')
    expect(screen.getByRole('article', { name: 'Role Admins' })).toHaveTextContent('No tools in this role yet.')
    expect(sharedTools(roles)).toEqual(['canvas_tab_auditor'])
  })

  it('insists on DOMAIN\\username for people', async () => {
    mockApi()
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.type(screen.getByLabelText('Add person'), 'abe@example.edu')
    await user.click(screen.getByRole('button', { name: 'Add person' }))
    expect(screen.getByRole('alert')).toHaveTextContent('EXAMPLE\\jdoe')
    expect(screen.queryByRole('row', { name: /abe/ })).not.toBeInTheDocument()
  })

  it('deleting a role takes it off people too', async () => {
    mockApi()
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.click(screen.getByRole('button', { name: 'Delete role' }))
    expect(within(screen.getByRole('row', { name: /jdoe/ })).getByText('No tools')).toBeInTheDocument()
  })

  it('warns when enforcing would leave listed people with nothing', async () => {
    mockApi({ loaded: view({ users: { 'example\\abe': { name: 'EXAMPLE\\abe', roles: [] } } }) })
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.click(screen.getByLabelText('Enforce permissions'))
    expect(screen.getByText(/1 listed person has no\s+roles and will see no tools: abe/)).toBeInTheDocument()
  })

  /** Someone else saved first: say so and offer a reload, keeping the edits on screen. */
  it('handles a save conflict', async () => {
    mockApi({ onSave: () => jsonResponse({ detail: 'Someone else changed the permissions.' }, 409) })
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.click(screen.getByLabelText('Enforce permissions'))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Someone else changed/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() => expect(screen.getByLabelText('Enforce permissions')).not.toBeChecked())
  })

  it('shows why a save was refused', async () => {
    mockApi({ onSave: () => jsonResponse({ detail: 'This would remove your own admin access.' }, 422) })
    const user = userEvent.setup()
    render(<PermissionsPage tools={TOOLS} />)
    await screen.findByRole('article', { name: 'Role Reports' })
    await user.click(screen.getByLabelText('Enforce permissions'))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('This would remove your own admin access.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reload' })).not.toBeInTheDocument()
  })

  it('shows the server message when it can\'t load', async () => {
    mockApi({ loaded: () => jsonResponse({ detail: 'Only dashboard admins can do this.' }, 403) })
    render(<PermissionsPage tools={TOOLS} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Only dashboard admins can do this.')
  })
})

describe('PermissionsPage and the AD group', () => {
  const GROUP = 'EXAMPLE\\Dashboard Users'
  const synced = members => ({ group: GROUP, synced_at: '2026-12-10T12:00:00+00:00', members })

  it('flags listed people who are no longer in the group', async () => {
    mockApi({ directory: synced([{ name: 'EXAMPLE\\abe', display_name: 'Abe Lincoln' }]) })
    render(<PermissionsPage tools={TOOLS} />)
    const row = await screen.findByRole('row', { name: /jdoe/ })
    expect(within(row).getByText('Not in the AD group')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Load people/ })).not.toBeInTheDocument()
  })

  /** Display names from the group show beside sign-in names, matched ignoring case. */
  it('shows display names from the group', async () => {
    mockApi({ directory: synced([{ name: 'EXAMPLE\\JDoe', display_name: 'Jane Doe' }]) })
    render(<PermissionsPage tools={TOOLS} />)
    const row = await screen.findByRole('row', { name: /Jane Doe jdoe/ })
    expect(within(row).queryByText('Not in the AD group')).not.toBeInTheDocument()
  })

})

describe('roleIdFor', () => {
  it('makes a unique, URL-safe id from the name', () => {
    expect(roleIdFor("Dean's office", [])).toBe('dean-s-office')
    expect(roleIdFor('Reports', ['reports'])).toBe('reports-2')
    expect(roleIdFor('!!!', [])).toBe('role')
  })
})
