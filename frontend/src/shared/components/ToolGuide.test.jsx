import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import ToolGuide from './ToolGuide.jsx'

const TOOLS = [
  { slug: 'canvas_tab_auditor', path: '/canvas_tab_auditor', label: 'Canvas Tab Auditor' },
  { slug: 'delete_inactive',    path: '/delete_inactive',    label: 'Delete Inactive Enrollments' },
  { slug: 'pdf_to_docx',        path: '/pdf_to_docx',        label: 'PDF to DOCX' },
]

const ROLES = [
  { id: 'instructional-designer', name: 'Instructional Designer', admin: false, tools: ['pdf_to_docx', 'publish_courses'] },
  { id: 'instructional-technologist', name: 'Instructional Technologist', admin: true, tools: ['canvas_tab_auditor', 'delete_inactive'] },
]

function renderGuide() {
  return render(<MemoryRouter><ToolGuide tools={TOOLS} roles={ROLES} /></MemoryRouter>)
}

describe('ToolGuide', () => {
  /** Each tool has an entry with its title linking to the tool, what it does, when, and what it needs. */
  it('describes each tool under its role', () => {
    renderGuide()
    const entry = screen.getByRole('article', { name: 'Canvas Tab Auditor' })
    expect(within(entry).getByRole('link', { name: 'Canvas Tab Auditor' })).toHaveAttribute('href', '/canvas_tab_auditor')
    expect(within(entry).getByText('What it does')).toBeInTheDocument()
    expect(within(entry).getByText('When to run it')).toBeInTheDocument()
    expect(within(entry).getByText('What you need')).toBeInTheDocument()
    expect(within(entry).getByText('Read-only')).toBeInTheDocument()
    expect(within(entry).queryByText('Undo')).not.toBeInTheDocument()

    const admin = screen.getByRole('region', { name: 'Instructional Technologist' })
    expect(within(admin).getByRole('article', { name: 'Canvas Tab Auditor' })).toBeInTheDocument()
  })

  /** A Canvas-changing tool says what a real run changes and how to undo it. */
  it('spells out what the Canvas-changing tools change', () => {
    renderGuide()
    const section = screen.getByRole('region', { name: /Changes Canvas/ })
    const entry = within(section).getByRole('article', { name: 'Delete Inactive Enrollments' })
    expect(within(entry).getByText('Changes Canvas')).toBeInTheDocument()
    expect(within(entry).getByText('Used by')).toBeInTheDocument()
    expect(within(entry).getByText('Instructional Technologist')).toBeInTheDocument()
    expect(within(entry).getByText('What a real run changes')).toBeInTheDocument()
    expect(within(entry).getByText(/Permanently deletes/)).toBeInTheDocument()
    expect(within(entry).getByText(/rollback CSV/)).toBeInTheDocument()
  })

  it('marks the one tool that never uses Canvas', () => {
    renderGuide()
    expect(within(screen.getByRole('article', { name: 'PDF to DOCX' })).getByText('No Canvas')).toBeInTheDocument()
  })

  /** The filter matches titles and description text, and says when nothing matches. */
  it('filters by name or description', async () => {
    renderGuide()
    const box = screen.getByRole('searchbox', { name: 'Find a tool' })

    await userEvent.type(box, 'enrollments')
    expect(screen.getAllByRole('article').map(a => a.getAttribute('aria-labelledby')))
      .toEqual(['guide-delete_inactive'])

    await userEvent.clear(box)
    await userEvent.type(box, 'word file')
    expect(screen.getByRole('article', { name: 'PDF to DOCX' })).toBeInTheDocument()
    expect(screen.queryByRole('article', { name: 'Canvas Tab Auditor' })).not.toBeInTheDocument()

    await userEvent.clear(box)
    await userEvent.type(box, 'zzz')
    expect(screen.queryAllByRole('article')).toHaveLength(0)
    expect(screen.getByText(/No tool matches/)).toBeInTheDocument()
  })
})
