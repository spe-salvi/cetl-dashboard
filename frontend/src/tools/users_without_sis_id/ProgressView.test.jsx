import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 3, total: 8, pct: 38, desc: 'Verified 3/8 candidate(s)' }
const STATS = { total_scanned: 1200, without_sis_id: 14, permission_warning: false, verify_logins: true, unverified: 0 }

describe('ProgressView', () => {
  /** While running, the description and the completed/total counts show. */
  it('shows progress while scanning', () => {
    render(<ProgressView progress={RUNNING} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Scanning…')).toBeInTheDocument()
    expect(screen.getByText('Verified 3/8 candidate(s)')).toBeInTheDocument()
    expect(screen.getByText('3 / 8')).toBeInTheDocument()
    expect(screen.getByText('38%')).toBeInTheDocument()
  })

  /** Once stats arrive, the scanned and without-SIS counts show. */
  it('shows the summary stats when complete', () => {
    render(<ProgressView progress={RUNNING} stats={STATS} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Report complete')).toBeInTheDocument()
    expect(screen.getByText((1200).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('scanned')).toBeInTheDocument()
    expect(screen.getByText('14')).toBeInTheDocument()
    expect(screen.getByText('without SIS')).toBeInTheDocument()
    expect(screen.queryByText('Results may be unreliable')).not.toBeInTheDocument()
    expect(screen.queryByText('Some users could not be verified')).not.toBeInTheDocument()
  })

  /** The permission warning appears when no scanned user had an SIS ID. */
  it('warns when the token likely cannot read SIS IDs', () => {
    render(<ProgressView progress={RUNNING} stats={{ ...STATS, permission_warning: true }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Results may be unreliable')).toBeInTheDocument()
  })

  /** Users whose logins could not be read are called out with their count. */
  it('warns about unverified users', () => {
    render(<ProgressView progress={RUNNING} stats={{ ...STATS, unverified: 3 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Some users could not be verified')).toBeInTheDocument()
    expect(screen.getByText(/logins for 3 user\(s\)/)).toBeInTheDocument()
  })

  /** An error replaces the progress view and offers a way to start over. */
  it('shows the error and a start-over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={RUNNING} stats={null} error="Report cancelled." onReset={onReset} />)
    expect(screen.getByText('Report failed')).toBeInTheDocument()
    expect(screen.getByText('Report cancelled.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
