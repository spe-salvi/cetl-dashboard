import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

describe('ProgressView', () => {
  /** While running, the latest message is the current step and earlier ones go in the log. */
  it('shows the current step and earlier messages while running', () => {
    render(<ProgressView messages={['Logging in...', 'Fetching courses...']} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Building report…')).toBeInTheDocument()
    expect(screen.getByText('Fetching courses...')).toBeInTheDocument()
    expect(screen.getByText('Logging in...')).toBeInTheDocument()
  })

  /** When done, the row/course/teacher counts are shown. */
  it('shows summary counts when complete', () => {
    const stats = { row_count: 1234, course_count: 12, teacher_count: 9, warning_count: 0 }
    render(<ProgressView messages={['x']} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Run complete')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('courses')).toBeInTheDocument()
    expect(screen.queryByText('skipped')).not.toBeInTheDocument()
  })

  /** Skipped items are counted and their warning messages listed after the run. */
  it('lists warnings and a skipped count when complete', () => {
    const stats = { row_count: 5, course_count: 1, teacher_count: 1, warning_count: 1 }
    render(<ProgressView messages={[]} warnings={['Skipped course 5: 403']} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('skipped')).toBeInTheDocument()
    expect(screen.getByText('Skipped course 5: 403')).toBeInTheDocument()
  })

  /** An empty report gets a hint to check the term and marker. */
  it('explains an empty report', () => {
    render(<ProgressView messages={[]} stats={{ row_count: 0 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('No rows produced')).toBeInTheDocument()
  })

  /** An error replaces everything with the message and a Start over button. */
  it('shows the error and calls onReset from Start over', () => {
    const onReset = vi.fn()
    render(<ProgressView messages={['x']} stats={null} error="Automatic Canvas login failed" onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Automatic Canvas login failed')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '← Start over' }))
    expect(onReset).toHaveBeenCalled()
  })
})
