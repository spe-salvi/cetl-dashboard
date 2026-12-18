import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Nav from './Nav.jsx'
import Header from './Header.jsx'
import { initials } from '../../toolCatalog.js'

const TOOLS = [
  { slug: 'canvas_tab_auditor', path: '/canvas_tab_auditor', label: 'Canvas Tab Auditor' },
  { slug: 'publish_courses',    path: '/publish_courses',    label: 'Publish Courses' },
  { slug: 'pdf_to_docx',        path: '/pdf_to_docx',        label: 'PDF to DOCX' },
]

const ROLES = [
  { id: 'instructional-designer', name: 'Instructional Designer', admin: false, tools: ['pdf_to_docx', 'publish_courses'] },
  { id: 'instructional-technologist', name: 'Instructional Technologist', admin: true, tools: ['canvas_tab_auditor', 'delete_inactive'] },
]

describe('Nav', () => {
  /** Every tool gets a sidebar link to its page. */
  it('links each tool', () => {
    render(<MemoryRouter><Nav tools={TOOLS} /></MemoryRouter>)

    const nav = screen.getByRole('navigation', { name: 'Tools' })
    expect(within(nav).getByRole('link', { name: 'Canvas Tab Auditor' })).toHaveAttribute('href', '/canvas_tab_auditor')
    expect(within(nav).getByRole('link', { name: 'Publish Courses' })).toHaveAttribute('href', '/publish_courses')
    expect(within(nav).queryByRole('link', { name: 'Home' })).not.toBeInTheDocument()   // in the header now
  })

  /** Tools sit under their role; the Canvas-changing ones are in their own group. */
  it('groups tools by role', () => {
    render(<MemoryRouter><Nav tools={TOOLS} roles={ROLES} /></MemoryRouter>)

    const groups = screen.getAllByRole('group')
    expect(groups.map(g => g.getAttribute('aria-label')))
      .toEqual(['Instructional Designer', 'Instructional Technologist', 'Changes Canvas'])
    const publish = within(groups[2]).getByRole('link', { name: 'Publish Courses' })
    expect(publish).toHaveTextContent('Instructional Designer')   // who runs it, under the name
    expect(within(groups[2]).queryByRole('link', { name: 'Canvas Tab Auditor' })).not.toBeInTheDocument()
  })

  /** The link for the current page is marked active (aria-current), others are not. */
  it('marks the current tool as active', () => {
    render(<MemoryRouter initialEntries={['/publish_courses']}><Nav tools={TOOLS} /></MemoryRouter>)

    expect(screen.getByRole('link', { name: 'Publish Courses' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'PDF to DOCX' })).not.toHaveAttribute('aria-current')
  })

  /** Without roles, everything is under one "Tools" group plus Changes Canvas, with no "used by" line. */
  it('puts tools in one group when there are no roles', () => {
    render(<MemoryRouter><Nav tools={TOOLS} /></MemoryRouter>)
    const groups = screen.getAllByRole('group')
    expect(groups.map(g => g.getAttribute('aria-label'))).toEqual(['Tools', 'Changes Canvas'])
    expect(within(groups[1]).getByRole('link', { name: 'Publish Courses' })).toHaveTextContent(/^Publish Courses$/)
  })

  it('makes initials badges from role names', () => {
    expect(initials('Instructional Designer')).toBe('ID')
    expect(initials('Dean')).toBe('D')
    expect(initials('Liz and Bri')).toBe('LB')
  })
})

describe('Header', () => {
  /** The dashboard title links back to the home page. */
  it('links the title to home', () => {
    render(<MemoryRouter><Header /></MemoryRouter>)
    const title = screen.getByRole('heading', { name: 'CETL Dashboard' })
    expect(title.closest('a')).toHaveAttribute('href', '/')
  })

  /** Home and the Tool Guide are in the header, with the current one marked. */
  it('links Home and the Tool Guide', () => {
    render(<MemoryRouter initialEntries={['/guide']}><Header /></MemoryRouter>)
    const site = screen.getByRole('navigation', { name: 'Site' })
    expect(within(site).getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/')
    expect(within(site).getByRole('link', { name: 'Tool Guide' })).toHaveAttribute('aria-current', 'page')
  })
})
