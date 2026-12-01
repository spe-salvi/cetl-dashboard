import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 2, total: 5, pct: 40, desc: 'Scanned 2/5 course(s)' }

describe('ProgressView', () => {
  /** While running, the description and the completed/total counts show. */
  it('shows progress while scanning', () => {
    render(<ProgressView progress={RUNNING} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Scanning courses…')).toBeInTheDocument()
    expect(screen.getByText('Scanned 2/5 course(s)')).toBeInTheDocument()
    expect(screen.getByText('2 / 5')).toBeInTheDocument()
    expect(screen.getByText('40%')).toBeInTheDocument()
  })

  /** Once stats arrive, the three summary numbers show. */
  it('shows the summary stats when complete', () => {
    const stats = { courses_found: 120, courses_with_matches: 4, types_found: 7 }
    render(<ProgressView progress={RUNNING} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Scan complete')).toBeInTheDocument()
    expect(screen.getByText('120')).toBeInTheDocument()
    expect(screen.getByText('courses scanned')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
    expect(screen.getByText('7')).toBeInTheDocument()
    expect(screen.queryByText(/No Microsoft OneNote/)).not.toBeInTheDocument()
  })

  /** A completed scan with zero matches shows the "nothing found" notice. */
  it('shows a notice when nothing was found', () => {
    const stats = { courses_found: 10, courses_with_matches: 0, types_found: 0 }
    render(<ProgressView progress={RUNNING} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('No Microsoft OneNote/Office 365 usage found')).toBeInTheDocument()
  })

  /** An error replaces the progress display, and Start over calls onReset. */
  it('shows the error and a Start over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={RUNNING} stats={null} error="Unauthorized" onReset={onReset} />)
    expect(screen.getByText('Scan failed')).toBeInTheDocument()
    expect(screen.getByText('Unauthorized')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
