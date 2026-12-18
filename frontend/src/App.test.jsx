import { render, screen, within, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import App from './App.jsx'
import { TOOL_INFO } from './toolCatalog.js'

/** Render the whole app shell at a given URL. */
function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}

/** The sidebar's section groups (the sidebar is on every page but home; /guide needs no fetches). */
function sidebarGroups() {
  return within(screen.getByRole('navigation', { name: 'Tools' })).getAllByRole('group')
}

/** A link's visible tool name, without the "used by" line under it. */
const toolName = a => a.firstChild.textContent

describe('App shell', () => {
  beforeEach(() => {
    // The home page's cache panel and some tool pages fetch on mount;
    // answer everything with an empty-but-valid body.
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ hits: 0, misses: 0, namespaces: {} }),
    })
  })

  /** With no roles from /api/me, the sidebar lists all 20 tools in one group plus Changes Canvas, sorted by label. */
  it('lists every tool in the sidebar', () => {
    renderAt('/guide')
    const groups = sidebarGroups()
    expect(groups.map(g => g.getAttribute('aria-label'))).toEqual(['Tools', 'Changes Canvas'])

    const labels = groups.flatMap(g => within(g).getAllByRole('link').map(toolName))
    expect(labels).toHaveLength(20)
    expect(new Set(labels).size).toBe(20)
    expect(labels).not.toContain('Respondus Seats')
    expect(labels).not.toContain('Support Log Builder')
    for (const g of groups) {
      const inGroup = within(g).getAllByRole('link').map(toolName)
      const sorted = [...inGroup].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
      expect(inGroup).toEqual(sorted)
    }
  })

  /** Every tool page has a catalog entry and vice versa, so none drops out of the sidebar or the guide. */
  it('has a Tool Guide entry for every tool and no stale entries', () => {
    renderAt('/guide')
    const slugs = sidebarGroups()
      .flatMap(g => within(g).getAllByRole('link').map(a => a.getAttribute('href').slice(1)))
    expect([...slugs].sort()).toEqual(Object.keys(TOOL_INFO).sort())
    for (const info of Object.values(TOOL_INFO)) {
      expect(info.tagline).toBeTruthy()
      expect(info.summary).toBeTruthy()
    }
  })

  /** Exactly the Canvas-changing tools are in the Changes Canvas section, and it comes last. */
  it('lists the tools that change Canvas in their own section', () => {
    renderAt('/guide')
    const groups = sidebarGroups()
    const last = groups[groups.length - 1]
    expect(last).toHaveAttribute('aria-label', 'Changes Canvas')
    const writers = within(last).getAllByRole('link').map(a => a.getAttribute('href').slice(1)).sort()
    const expected = Object.entries(TOOL_INFO).filter(([, i]) => i.changesCanvas).map(([slug]) => slug).sort()
    expect(writers).toEqual(expected)
    expect(writers).toEqual(['delete_inactive', 'portfolio_copy', 'portfolio_provisioning', 'publish_courses'])
  })

  /** The roles from /api/me group the sidebar; tools in no role go under "Other tools". */
  it('groups the sidebar by the roles from /api/me', async () => {
    const me = {
      user: 'EXAMPLE\\jdoe', admin: true, enforced: false, tools: [],
      roles: [
        { id: 'dean', name: 'Dean', admin: false, tools: ['portfolio_copy'] },
        { id: 'instructional-technologist', name: 'Instructional Technologist', admin: true, tools: ['canvas_tab_auditor'] },
      ],
    }
    global.fetch = vi.fn(url => Promise.resolve({
      ok: true,
      json: async () => (url === '/api/me' ? me : { hits: 0, misses: 0, namespaces: {} }),
    }))
    renderAt('/guide')
    await waitFor(() => expect(sidebarGroups().map(g => g.getAttribute('aria-label')))
      .toEqual(['Instructional Technologist', 'Other tools', 'Changes Canvas']))
    const changes = sidebarGroups()[2]
    expect(within(changes).getByRole('link', { name: /Portfolio Copy/ })).toHaveTextContent('Dean')
  })

  /** The Tool Guide is linked from the header and has an entry per tool. */
  it('serves the Tool Guide at /guide', () => {
    renderAt('/guide')
    const header = screen.getByRole('navigation', { name: 'Site' })
    expect(within(header).getByRole('link', { name: 'Tool Guide' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('heading', { level: 2, name: 'Tool Guide' })).toBeInTheDocument()
    expect(screen.getAllByRole('article')).toHaveLength(20)
  })

  /** The Activity page is linked from the header. */
  it('serves the Activity page at /activity', async () => {
    renderAt('/activity')
    const header = screen.getByRole('navigation', { name: 'Site' })
    expect(within(header).getByRole('link', { name: 'Activity' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('heading', { level: 2, name: 'Activity' })).toBeInTheDocument()
    expect(await screen.findByText('No activity recorded yet.')).toBeInTheDocument()
  })

  /** Once permissions are enforced, a non-admin sees only their tools and no admin pages. */
  it('limits what a non-admin sees when permissions are enforced', async () => {
    const me = { user: 'EXAMPLE\\jdoe', admin: false, enforced: true, tools: ['canvas_tab_auditor'] }
    global.fetch = vi.fn(url => Promise.resolve({
      ok: true,
      json: async () => (url === '/api/me' ? me : { hits: 0, misses: 0, namespaces: {} }),
    }))
    const { unmount } = renderAt('/')
    await waitFor(() => expect(screen.queryByRole('link', { name: /Delete Inactive/ })).not.toBeInTheDocument())
    expect(screen.getByRole('link', { name: /Canvas Tab Auditor/ })).toBeInTheDocument()
    const header = screen.getByRole('navigation', { name: 'Site' })
    expect(within(header).queryByRole('link', { name: 'Activity' })).not.toBeInTheDocument()
    expect(within(header).queryByRole('link', { name: 'Permissions' })).not.toBeInTheDocument()
    unmount()

    renderAt('/delete_inactive')
    expect(await screen.findByRole('heading', { name: 'No access' })).toBeInTheDocument()
    expect(screen.getByText(/Delete Inactive Enrollments/)).toBeInTheDocument()
  })

  /** Admins get the Permissions link. */
  it('shows admins the Permissions link', async () => {
    const me = { user: 'EXAMPLE\\boss', admin: true, enforced: true, tools: null }
    global.fetch = vi.fn(url => Promise.resolve({
      ok: true,
      json: async () => (url === '/api/me' ? me : { hits: 0, misses: 0, namespaces: {} }),
    }))
    renderAt('/guide')
    const header = screen.getByRole('navigation', { name: 'Site' })
    expect(await within(header).findByRole('link', { name: 'Permissions' })).toHaveAttribute('href', '/permissions')
    expect(within(header).getByRole('link', { name: 'Activity' })).toBeInTheDocument()
  })

  /** Home lists every tool itself, so it has no sidebar; tool pages keep theirs. */
  it('shows the sidebar on tool pages but not on home', async () => {
    const { unmount } = renderAt('/')
    await screen.findByText('misses')
    expect(screen.queryByRole('navigation', { name: 'Tools' })).not.toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Site' })).toBeInTheDocument()
    unmount()

    renderAt('/pdf_to_docx')
    expect(screen.getByRole('navigation', { name: 'Tools' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'PDF to DOCX' })).toHaveAttribute('aria-current', 'page')
  })

  /** Publish Courses warns that published courses with submissions can't be unpublished, on its page and in the guide. */
  it('notes that courses with submissions cannot be unpublished', () => {
    const { unmount } = renderAt('/publish_courses')
    expect(screen.getByRole('note')).toHaveTextContent('published courses that already have student submissions cannot be unpublished')
    unmount()

    renderAt('/guide')
    const entry = screen.getByRole('article', { name: 'Publish Courses' })
    expect(within(entry).getByText('Good to know')).toBeInTheDocument()
    expect(within(entry).getByText(/student submissions cannot be unpublished/)).toBeInTheDocument()
  })

  /** Every tool's link points at /<slug>. */
  it('routes each tool at a snake_case path', () => {
    renderAt('/guide')
    const hrefs = sidebarGroups().flatMap(g => within(g).getAllByRole('link').map(a => a.getAttribute('href')))
    for (const href of hrefs) {
      expect(href).toMatch(/^\/[a-z0-9_]+$/)
    }
    expect(hrefs).toContain('/download_course_content')
  })

  /** An unknown URL redirects to the home page. */
  it('redirects unknown paths home', async () => {
    renderAt('/no_such_tool')
    expect(screen.getByRole('heading', { level: 2, name: /^Good (morning|afternoon|evening)$/ })).toBeInTheDocument()
    await screen.findByText('misses')
  })
})
