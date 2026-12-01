import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

const STATS = {
  term_name: 'Fall 2026', row_count: 1234, failing_count: 7,
  counts_by_level: { undergrad: 1000, grad: 234 }, excluded_assignment_count: 0,
  failed_request_count: 0, courses_failed: [],
}

describe('ProgressView', () => {
  it('shows the live progress message while running', () => {
    render(<ProgressView progress={{ desc: 'Fetching enrollments...' }} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Building report…')).toBeInTheDocument()
    expect(screen.getByText('Fetching enrollments...')).toBeInTheDocument()
  })

  it('shows the summary stats once complete', () => {
    render(<ProgressView progress={{ desc: '' }} stats={STATS} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Report complete')).toBeInTheDocument()
    expect(screen.getByText('Fall 2026')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('234')).toBeInTheDocument()
    expect(screen.getByText('7')).toBeInTheDocument()
    expect(screen.queryByText('excluded assignments')).not.toBeInTheDocument()
    expect(screen.queryByText(/Canvas request\(s\) failed/)).not.toBeInTheDocument()
  })

  it('warns when no rows were produced', () => {
    render(<ProgressView progress={{ desc: '' }} stats={{ ...STATS, row_count: 0 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('No report rows were produced')).toBeInTheDocument()
  })

  it('warns about failed Canvas requests and names courses left out', () => {
    const stats = { ...STATS, failed_request_count: 3, courses_failed: ['202530-ENG-101-OL-B'] }
    render(<ProgressView progress={{ desc: '' }} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('3 Canvas request(s) failed')).toBeInTheDocument()
    expect(screen.getByText(/Courses left out entirely: 202530-ENG-101-OL-B/)).toBeInTheDocument()
    expect(screen.getByText('failed requests')).toBeInTheDocument()
  })

  it('shows the excluded-assignment count when there are any', () => {
    render(<ProgressView progress={{ desc: '' }} stats={{ ...STATS, excluded_assignment_count: 4 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('excluded assignments')).toBeInTheDocument()
  })

  it('shows the error and a working start-over button', () => {
    const onReset = vi.fn()
    render(<ProgressView progress={{ desc: '' }} stats={null} error="Run cancelled." onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalled()
  })
})
