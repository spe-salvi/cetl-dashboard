import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import AuditPage from './AuditPage.jsx'

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ report: null }) })))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AuditPage', () => {
  it('opens on the CAS comparison with the report upload and type choices', async () => {
    render(<AuditPage />)
    await waitFor(() => expect(screen.getByText('No report uploaded yet')).toBeInTheDocument())
    expect(screen.getByRole('tab', { name: /Compare to Center for Student Success report/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByLabelText('Extra time')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run audit' })).toBeInTheDocument()
  })

  it('switches to the stand-alone extensions report, which needs no CAS report', async () => {
    render(<AuditPage />)
    fireEvent.click(screen.getByRole('tab', { name: /Extensions & attempts/ }))
    expect(screen.queryByText('1. Center for Student Success approved accommodations')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Extra time')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run report' })).toBeInTheDocument()
  })
})
