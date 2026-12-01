import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Nav from './Nav.jsx'
import Header from './Header.jsx'

const TOOLS = [
  { slug: 'alpha', path: '/alpha', label: 'Alpha Tool' },
  { slug: 'beta',  path: '/beta',  label: 'Beta Tool' },
]

describe('Nav', () => {
  /** Every tool in the registry gets a sidebar link to its page, plus Home. */
  it('links Home and each tool', () => {
    render(<MemoryRouter><Nav tools={TOOLS} /></MemoryRouter>)

    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/')
    expect(screen.getByRole('link', { name: 'Alpha Tool' })).toHaveAttribute('href', '/alpha')
    expect(screen.getByRole('link', { name: 'Beta Tool' })).toHaveAttribute('href', '/beta')
  })

  /** The link for the current page is marked active (aria-current), others are not. */
  it('marks the current tool as active', () => {
    render(<MemoryRouter initialEntries={['/beta']}><Nav tools={TOOLS} /></MemoryRouter>)

    expect(screen.getByRole('link', { name: 'Beta Tool' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current')
  })
})

describe('Header', () => {
  /** The dashboard title links back to the home page. */
  it('links the title to home', () => {
    render(<MemoryRouter><Header /></MemoryRouter>)
    const title = screen.getByRole('heading', { name: 'CETL Dashboard' })
    expect(title.closest('a')).toHaveAttribute('href', '/')
  })
})
