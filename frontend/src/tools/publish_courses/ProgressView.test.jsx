import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const IDLE_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }

describe('ProgressView', () => {
  it('shows counts while applying', () => {
    render(
      <ProgressView
        progress={{ completed: 3, total: 10, pct: 30, desc: 'Applying publish (3/10)' }}
        stats={null} error={null} onReset={vi.fn()}
      />,
    )
    expect(screen.getByText('Applying…')).toBeInTheDocument()
    expect(screen.getByText('3 / 10')).toBeInTheDocument()
    expect(screen.getByText('30%')).toBeInTheDocument()
  })

  it('shows the resolving phase before courses are fetched', () => {
    render(
      <ProgressView
        progress={{ ...IDLE_PROGRESS, desc: 'Resolving enrollment term...' }}
        stats={null} error={null} onReset={vi.fn()}
      />,
    )
    expect(screen.getByText('Resolving term…')).toBeInTheDocument()
  })

  it('summarises a real run and calls out failures', () => {
    render(
      <ProgressView
        progress={IDLE_PROGRESS}
        stats={{ dry_run: false, matched_filter: 5, counts: { success: 3, skipped: 1, failed: 1 } }}
        error={null} onReset={vi.fn()}
      />,
    )
    expect(screen.getByText('Run complete')).toBeInTheDocument()
    expect(screen.getByText('1 course failed')).toBeInTheDocument()
    expect(screen.getByText('failed')).toBeInTheDocument()
  })

  it('summarises a preview with a would-apply count and no failure callout', () => {
    render(
      <ProgressView
        progress={IDLE_PROGRESS}
        stats={{ dry_run: true, matched_filter: 2, counts: { dry_run: 2 } }}
        error={null} onReset={vi.fn()}
      />,
    )
    expect(screen.getByText('Preview complete')).toBeInTheDocument()
    expect(screen.getByText('would apply')).toBeInTheDocument()
    expect(screen.queryByText(/course(s)? failed/)).not.toBeInTheDocument()
  })

  it('shows the error with a working Start over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={IDLE_PROGRESS} stats={null} error="Run cancelled." onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    await userEvent.setup().click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalled()
  })
})
