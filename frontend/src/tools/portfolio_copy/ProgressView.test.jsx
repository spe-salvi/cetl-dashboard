import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const SUMMARY = {
  dry_run: false, profile: 'faculty_awards', portfolios_scanned: 12,
  portfolios_not_found: 0, copies_succeeded: 10, copies_failed: 2, sub_accounts_failed: [],
}

describe('ProgressView', () => {
  it('shows the latest progress message while running', () => {
    render(<ProgressView progress={{ desc: 'Processing sub-account: HSS' }} summary={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Copying portfolios…')).toBeInTheDocument()
    expect(screen.getByText('Processing sub-account: HSS')).toBeInTheDocument()
  })

  it('shows the summary counts when a real run completes', () => {
    render(<ProgressView progress={{ desc: 'Complete' }} summary={SUMMARY} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Run complete')).toBeInTheDocument()
    expect(screen.getByText('12')).toBeInTheDocument()
    expect(screen.getByText('10')).toBeInTheDocument()
    expect(screen.getByText('failed')).toBeInTheDocument()
    expect(screen.queryByText('not found')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('labels a dry run and shows not-found counts for Tenure & Promotion', () => {
    render(<ProgressView progress={{}} summary={{ ...SUMMARY, dry_run: true, profile: 'tenure_promotion', portfolios_not_found: 3 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Dry run complete')).toBeInTheDocument()
    expect(screen.getByText('not found')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
  })

  it('shows the old-course count only for overwrite runs, worded for dry and real runs', () => {
    const { rerender } = render(<ProgressView progress={{}} summary={SUMMARY} error={null} onReset={vi.fn()} />)
    expect(screen.queryByText(/old (deleted|to delete)/)).not.toBeInTheDocument()
    rerender(<ProgressView progress={{}} summary={{ ...SUMMARY, overwrite: true, old_courses_deleted: 4 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('old deleted')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
    rerender(<ProgressView progress={{}} summary={{ ...SUMMARY, dry_run: true, overwrite: true, old_courses_deleted: 4 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('old to delete')).toBeInTheDocument()
  })

  it('warns about sub-accounts that could not be scanned', () => {
    render(<ProgressView progress={{}} summary={{ ...SUMMARY, sub_accounts_failed: ['HSS Portfolios'] }} error={null} onReset={vi.fn()} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Could not scan: HSS Portfolios')
  })

  it('shows an error with a Start over button', async () => {
    const user = userEvent.setup()
    const onReset = vi.fn()
    render(<ProgressView progress={{}} summary={null} error="Run cancelled." onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalled()
  })
})
