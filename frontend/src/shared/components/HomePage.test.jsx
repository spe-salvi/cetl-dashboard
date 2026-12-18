import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import HomePage from './HomePage.jsx'

const TOOLS = [
  { slug: 'canvas_tab_auditor', path: '/canvas_tab_auditor', label: 'Canvas Tab Auditor' },
  { slug: 'publish_courses',    path: '/publish_courses',    label: 'Publish Courses' },
  { slug: 'pdf_to_docx',        path: '/pdf_to_docx',        label: 'PDF to DOCX' },
]

const ROLES = [
  { id: 'instructional-designer', name: 'Instructional Designer', admin: false, tools: ['pdf_to_docx', 'publish_courses'] },
  { id: 'instructional-technologist', name: 'Instructional Technologist', admin: true, tools: ['canvas_tab_auditor', 'delete_inactive'] },
]

function renderHome() {
  return render(<MemoryRouter><HomePage tools={TOOLS} roles={ROLES} /></MemoryRouter>)
}

describe('HomePage', () => {
  beforeEach(() => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ hits: 0, misses: 0, namespaces: {} }),
    })
  })

  /** Each tool is a link under its role's card; the Canvas-changing ones are in their own card. */
  it('lists each tool under its role, with a tagline', async () => {
    renderHome()

    const technologist = screen.getByRole('region', { name: 'Instructional Technologist' })
    const tab = within(technologist).getByRole('link', { name: /Canvas Tab Auditor/ })
    expect(tab).toHaveAttribute('href', '/canvas_tab_auditor')
    expect(tab).toHaveTextContent('Which courses show a given tool or tab')
    expect(within(technologist).getByText('1 tool')).toBeInTheDocument()

    const changes = screen.getByRole('region', { name: 'Changes Canvas' })
    const publish = within(changes).getByRole('link', { name: /Publish Courses/ })
    expect(publish).toHaveAttribute('href', '/publish_courses')
    expect(publish).toHaveTextContent('Instructional Designer')
    expect(within(changes).queryByRole('link', { name: /PDF to DOCX/ })).not.toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Tool Guide' })).toHaveAttribute('href', '/guide')
    await screen.findByText('misses')
  })

  /** Typing in the search box narrows the tools, and hides empty sections. */
  it('filters tools as you type', async () => {
    renderHome()
    const box = screen.getByRole('searchbox', { name: 'Search tools' })

    await userEvent.type(box, 'word')
    expect(screen.getByRole('link', { name: /PDF to DOCX/ })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Canvas Tab Auditor/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Changes Canvas' })).not.toBeInTheDocument()

    await userEvent.clear(box)
    await userEvent.type(box, 'designer')    // the role that uses it counts too
    expect(screen.getByRole('link', { name: /Publish Courses/ })).toBeInTheDocument()  // Changes Canvas card
    expect(screen.getByRole('link', { name: /PDF to DOCX/ })).toBeInTheDocument()      // role card
    expect(screen.queryByRole('link', { name: /Canvas Tab Auditor/ })).not.toBeInTheDocument()

    await userEvent.clear(box)
    await userEvent.type(box, 'zzz')
    expect(screen.getByText(/No tool matches/)).toBeInTheDocument()
    await screen.findByText('misses')
  })

  /** The greeting depends on the time of day. */
  it('greets the user', async () => {
    renderHome()
    expect(screen.getByRole('heading', { level: 2, name: /^Good (morning|afternoon|evening)$/ })).toBeInTheDocument()
    await screen.findByText('misses')
  })

  /** The shared cache panel is on the home page and loads its stats. */
  it('includes the shared cache stats', async () => {
    renderHome()

    expect(screen.getByRole('heading', { name: 'Shared cache' })).toBeInTheDocument()
    expect(await screen.findByText('misses')).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/cache/stats')
  })
})
