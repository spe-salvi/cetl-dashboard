import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

const STATS = {
  term_name: 'Spring 2027', search_term: '-GK', course_count: 12, student_count: 1234,
  row_count: 37, failed_request_count: 0, courses_failed: [],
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
    expect(screen.getByText('Spring 2027')).toBeInTheDocument()
    expect(screen.getByText('12')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('37')).toBeInTheDocument()
    expect(screen.queryByText('No GK courses found')).not.toBeInTheDocument()
    expect(screen.queryByText(/Canvas request\(s\) failed/)).not.toBeInTheDocument()
  })

  it('warns when the term has no GK courses', () => {
    render(<ProgressView progress={{ desc: '' }} stats={{ ...STATS, course_count: 0 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('No GK courses found')).toBeInTheDocument()
    expect(screen.getByText('No course in Spring 2027 has -GK in its SIS course ID.')).toBeInTheDocument()
  })

  it('warns about failed Canvas requests and names courses left out', () => {
    const stats = { ...STATS, failed_request_count: 3, courses_failed: ['202710-ENG-101-GK-A'] }
    render(<ProgressView progress={{ desc: '' }} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('3 Canvas request(s) failed')).toBeInTheDocument()
    expect(screen.getByText(/Courses left out entirely: 202710-ENG-101-GK-A/)).toBeInTheDocument()
    expect(screen.getByText('failed requests')).toBeInTheDocument()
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

describe('ProgressView parent file stats', () => {
  const base = { term_name: 'Spring 2027', course_count: 3, student_count: 10, row_count: 4, failed_request_count: 0 }

  it('shows matched and unmatched counts when a parent file was used', () => {
    render(<ProgressView progress={{ desc: '' }} stats={{ ...base, parent_file_loaded: true, parents_matched: 3, parents_unmatched: 1 }} error={null} onReset={() => {}} />)
    expect(screen.getByText('with parent emails')).toBeInTheDocument()
    expect(screen.getByText('not in parent file')).toBeInTheDocument()
  })

  it('hides the parent counts when no file was stored', () => {
    render(<ProgressView progress={{ desc: '' }} stats={{ ...base, parent_file_loaded: false, parents_matched: 0, parents_unmatched: 4 }} error={null} onReset={() => {}} />)
    expect(screen.queryByText('with parent emails')).not.toBeInTheDocument()
  })
})
