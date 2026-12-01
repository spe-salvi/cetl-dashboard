import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import HomePage from './HomePage.jsx'

const TOOLS = [
  { slug: 'alpha', path: '/alpha', label: 'Alpha Tool' },
  { slug: 'beta',  path: '/beta',  label: 'Beta Tool' },
]

describe('HomePage', () => {
  beforeEach(() => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ hits: 0, misses: 0, namespaces: {} }),
    })
  })

  /** Each tool gets a tile linking to its page. */
  it('renders a tile per tool', async () => {
    render(<MemoryRouter><HomePage tools={TOOLS} /></MemoryRouter>)

    expect(screen.getByRole('link', { name: /Alpha Tool/ })).toHaveAttribute('href', '/alpha')
    expect(screen.getByRole('link', { name: /Beta Tool/ })).toHaveAttribute('href', '/beta')
    await screen.findByText('misses')
  })

  /** The shared cache panel is on the home page and loads its stats. */
  it('includes the shared cache stats', async () => {
    render(<MemoryRouter><HomePage tools={TOOLS} /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Shared cache' })).toBeInTheDocument()
    expect(await screen.findByText('misses')).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/cache/stats')
  })
})
