import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

const COURSES = [
  { course_id: 1, course_code: 'THE-101', course_name: 'Intro to Theology', succeeded: true, error: null },
  { course_id: 2, course_code: 'BUS-601', course_name: 'Business Ethics', succeeded: false, error: 'Export did not complete within 1800s' },
]

describe('ResultsTable', () => {
  it('renders one row per course with its status and error detail', () => {
    render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('Course results (2)')).toBeInTheDocument()
    const ok = screen.getByText('Intro to Theology').closest('tr')
    expect(within(ok).getByText('Exported')).toBeInTheDocument()
    const bad = screen.getByText('Business Ethics').closest('tr')
    expect(within(bad).getByText('Failed')).toBeInTheDocument()
    expect(within(bad).getByText('Export did not complete within 1800s')).toBeInTheDocument()
  })

  it('shows the download button only when there is an archive', () => {
    const { rerender } = render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.queryByRole('link', { name: /Download archive/ })).toBeNull()
    rerender(<ResultsTable courses={COURSES} downloadUrl="/api/download_course_content/j1/download" onReset={vi.fn()} />)
    expect(screen.getByRole('link', { name: /Download archive/ }))
      .toHaveAttribute('href', '/api/download_course_content/j1/download')
  })

  it('shows an empty message when the term had no courses', () => {
    render(<ResultsTable courses={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No courses were found for this term.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('calls onReset from Start new run', () => {
    const onReset = vi.fn()
    render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={onReset} />)
    fireEvent.click(screen.getByRole('button', { name: 'Start new run' }))
    expect(onReset).toHaveBeenCalled()
  })
})
