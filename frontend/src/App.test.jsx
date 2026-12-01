import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import App from './App.jsx'

/** Render the whole app shell at a given URL. */
function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}

describe('App shell', () => {
  beforeEach(() => {
    // The home page's cache panel and some tool pages fetch on mount;
    // answer everything with an empty-but-valid body.
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ hits: 0, misses: 0, namespaces: {} }),
    })
  })

  /** The sidebar lists all 20 tools, sorted alphabetically by label. */
  it('lists every tool in the sidebar in alphabetical order', async () => {
    renderAt('/')
    await screen.findByText('misses')
    const nav = screen.getByRole('navigation')
    const labels = within(nav).getAllByRole('link').map(a => a.textContent).filter(l => l !== 'Home')

    expect(labels).toHaveLength(20)
    expect(labels).not.toContain('Respondus Seats')
    expect(labels).not.toContain('Support Log Builder')
    const sorted = [...labels].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
    expect(labels).toEqual(sorted)
  })

  /** Every tool's nav link points at /<slug>. */
  it('routes each tool at a snake_case path', async () => {
    renderAt('/')
    await screen.findByText('misses')
    const nav = screen.getByRole('navigation')
    const hrefs = within(nav).getAllByRole('link').map(a => a.getAttribute('href'))
    for (const href of hrefs) {
      expect(href).toMatch(/^\/([a-z0-9_]+)?$/)
    }
    expect(hrefs).toContain('/download_course_content')
  })

  /** An unknown URL redirects to the home page. */
  it('redirects unknown paths home', async () => {
    renderAt('/no_such_tool')
    expect(screen.getByRole('heading', { name: 'Welcome' })).toBeInTheDocument()
    await screen.findByText('misses')
  })
})
