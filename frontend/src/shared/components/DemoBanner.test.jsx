import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'
import DemoBanner, { DemoUnavailable, useDemoInfo } from './DemoBanner.jsx'

const INFO = {
  demo: true,
  unavailable: { gradebook_export: 'Needs a real browser login.' },
  samples: [{ name: 'cas_report.xlsx', description: 'For Accommodations Audit', url: '/api/demo/samples/cas_report.xlsx' }],
}

/** Renders whatever useDemoInfo returns, so the hook can be tested through the DOM. */
function Probe() {
  const info = useDemoInfo()
  return <span>{info ? 'demo on' : 'demo off'}</span>
}

describe('DemoBanner', () => {
  it('renders nothing outside demo mode', () => {
    const { container } = render(<DemoBanner info={null} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('says the data is fake and lists the sample files on request', async () => {
    render(<DemoBanner info={INFO} />)
    expect(screen.getByRole('note', { name: 'Demo mode' })).toHaveTextContent(/fake Canvas/)
    expect(screen.queryByText('cas_report.xlsx')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Sample files to upload' }))
    const link = screen.getByRole('link', { name: 'cas_report.xlsx' })
    expect(link).toHaveAttribute('href', '/api/demo/samples/cas_report.xlsx')
    expect(screen.getByText(/ZIP password/)).toBeInTheDocument()
  })
})

describe('DemoUnavailable', () => {
  it('explains why a tool cannot run', () => {
    render(<DemoUnavailable reason="Needs a real browser login." />)
    expect(screen.getByRole('alert')).toHaveTextContent('Not available in the demo. Needs a real browser login.')
  })

  it('renders nothing for a tool that works in the demo', () => {
    const { container } = render(<DemoUnavailable reason={undefined} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('useDemoInfo', () => {
  afterEach(() => vi.restoreAllMocks())

  it('returns the payload when the backend is in demo mode', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => INFO })
    render(<Probe />)
    await waitFor(() => expect(screen.getByText('demo on')).toBeInTheDocument())
    expect(global.fetch).toHaveBeenCalledWith('/api/demo')
  })

  it('stays off when demo mode is off or the request fails', async () => {
    global.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ demo: false }) })
    render(<Probe />)
    await waitFor(() => expect(global.fetch).toHaveBeenCalled())
    expect(screen.getByText('demo off')).toBeInTheDocument()

    global.fetch = vi.fn().mockRejectedValue(new Error('offline'))
    render(<Probe />)
    await waitFor(() => expect(global.fetch).toHaveBeenCalled())
    expect(screen.getAllByText('demo off')).toHaveLength(2)
  })
})
