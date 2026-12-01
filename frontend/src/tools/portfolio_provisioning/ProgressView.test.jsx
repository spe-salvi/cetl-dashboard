import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const PROGRESS = { completed: 1, total: 4, pct: 25, desc: 'jsmith -> History' }

describe('ProgressView', () => {
  it('shows the running phase, current row and counts', () => {
    render(<ProgressView progress={PROGRESS} stats={null} skipped={[]} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Provisioning…')).toBeInTheDocument()
    expect(screen.getByText('jsmith -> History')).toBeInTheDocument()
    expect(screen.getByText('1 / 4')).toBeInTheDocument()
    expect(screen.getByText('25%')).toBeInTheDocument()
  })

  it('lists skipped rows', () => {
    render(<ProgressView progress={PROGRESS} stats={null} skipped={['Row 3: blank Department']} error={null} onReset={vi.fn()} />)
    expect(screen.getByText(/1 row\(s\) skipped/)).toBeInTheDocument()
    expect(screen.getByText('Row 3: blank Department')).toBeInTheDocument()
  })

  it('says dry run complete and shows the summary counts', () => {
    const stats = { dry_run: true, total: 4, succeeded: 2, needs_review: 1, failed: 1, skipped: 0 }
    render(<ProgressView progress={{ ...PROGRESS, pct: 100 }} stats={stats} skipped={[]} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Dry run complete')).toBeInTheDocument()
    expect(screen.getByText('needs review').previousSibling).toHaveTextContent('1')
    expect(screen.getByText('succeeded').previousSibling).toHaveTextContent('2')
  })

  it('says run complete for a live run', () => {
    const stats = { dry_run: false, total: 1, succeeded: 1, needs_review: 0, failed: 0, skipped: 0 }
    render(<ProgressView progress={PROGRESS} stats={stats} skipped={[]} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Run complete')).toBeInTheDocument()
  })

  it('shows the error and a start-over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={PROGRESS} stats={null} skipped={[]} error="Run cancelled." onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
