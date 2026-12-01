import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const IDLE_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }

/** Renders ProgressView with sensible defaults, overridable per test. */
function renderView(props = {}) {
  const onReset = vi.fn()
  render(
    <ProgressView
      progress={IDLE_PROGRESS} stats={null} warnings={[]} error={null}
      rollbackUrl={null} onReset={onReset} {...props}
    />,
  )
  return { onReset }
}

const DRY_STATS = {
  dry_run: true, cutoff: null, courses_scanned: 3, enrollments_found: 5,
  enrollments_targeted: 4, enrollments_skipped: 1, deletions_succeeded: 0, deletions_failed: 0,
}

describe('ProgressView', () => {
  it('shows the failure message and a Start over button on error', async () => {
    const user = userEvent.setup()
    const { onReset } = renderView({ error: 'Canvas 500' })
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Canvas 500')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })

  it('shows scanning progress with counts and percent', () => {
    renderView({ progress: { completed: 3, total: 10, pct: 30, desc: 'Scanning courses (3/10)' } })
    expect(screen.getByText('Scanning…')).toBeInTheDocument()
    expect(screen.getByText('3 / 10')).toBeInTheDocument()
    expect(screen.getByText('30%')).toBeInTheDocument()
  })

  it('labels the deletion phase as Deleting', () => {
    renderView({ progress: { completed: 1, total: 2, pct: 50, desc: 'Deleting enrollments (1/2)' } })
    expect(screen.getByText('Deleting…')).toBeInTheDocument()
  })

  it('lists warning messages', () => {
    renderView({ warnings: ['term_config.py was last reviewed 400 days ago'] })
    expect(screen.getByText('term_config.py was last reviewed 400 days ago')).toBeInTheDocument()
  })

  it('summarises a finished dry run with a would-delete count and preview rollback link', () => {
    renderView({ stats: DRY_STATS, rollbackUrl: '/api/delete_inactive/j/rollback' })
    expect(screen.getByText('Dry run complete')).toBeInTheDocument()
    expect(screen.getByText('would delete')).toBeInTheDocument()
    expect(screen.queryByText('deleted')).not.toBeInTheDocument()
    const link = screen.getByRole('link', { name: /Download rollback CSV \(preview\)/ })
    expect(link).toHaveAttribute('href', '/api/delete_inactive/j/rollback')
  })

  it('flags failed deletions after a real run', () => {
    renderView({
      stats: { ...DRY_STATS, dry_run: false, deletions_succeeded: 2, deletions_failed: 2 },
      rollbackUrl: '/api/delete_inactive/j/rollback',
    })
    expect(screen.getByText('Deletion complete')).toBeInTheDocument()
    expect(screen.getByText('2 deletions failed')).toBeInTheDocument()
    expect(screen.getByText('deleted')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download rollback CSV$/ })).toBeInTheDocument()
  })

  it('has no failure alert for a clean real run', () => {
    renderView({ stats: { ...DRY_STATS, dry_run: false, deletions_succeeded: 4 } })
    expect(screen.queryByText(/deletions? failed/)).not.toBeInTheDocument()
  })

  it('omits the rollback link when there is nothing to roll back', () => {
    renderView({ stats: { ...DRY_STATS, enrollments_targeted: 0 }, rollbackUrl: null })
    expect(screen.queryByRole('link', { name: /rollback/i })).not.toBeInTheDocument()
  })

  it('shows the cutoff used for a catch-up run', () => {
    renderView({ stats: { ...DRY_STATS, cutoff: '2026-05-12T04:00:00+00:00' } })
    expect(screen.getByText(/Cutoff: enrollments updated before/)).toBeInTheDocument()
  })
})
