import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

/** One report row with the given student/course/teacher. */
function row(student, course = 'THE-101-OL-A', teacher = 'Smith, J') {
  return {
    'SIS Course ID': course, 'Course Name': 'Intro Theology', 'Teacher Name': teacher,
    'Student Name': student, 'Current Score': '92', 'Last Student Interaction': '2026-05-01',
    'Ungraded Assignments': '', 'Professor Comment Count': 2,
    'Last Professor Comment': '2026-05-01 00:00 UTC', 'Last Commented Assignment': 'HW1',
  }
}

describe('ResultsTable', () => {
  /** Headers and row values render, and blank values show a dash. */
  it('renders headers and row values', () => {
    render(<ResultsTable rows={[row('Doe, Jane')]} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByRole('columnheader', { name: 'Teacher' })).toBeInTheDocument()
    expect(screen.getByText('Doe, Jane')).toBeInTheDocument()
    expect(screen.getByText('—')).toBeInTheDocument()
    expect(screen.getByText('1 of 1 rows')).toBeInTheDocument()
  })

  /** The filter matches on student, course or teacher and updates the count. */
  it('filters rows by text', () => {
    render(<ResultsTable rows={[row('Doe, Jane'), row('Roe, Rick', 'BIO-200-OL-B', 'Lee, K')]} downloadUrl="/dl" onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by course/), { target: { value: 'bio-200' } })
    expect(screen.getByText('Roe, Rick')).toBeInTheDocument()
    expect(screen.queryByText('Doe, Jane')).not.toBeInTheDocument()
    expect(screen.getByText('1 of 2 rows')).toBeInTheDocument()
  })

  /** Empty results and no-match filters each get their own message. */
  it('shows empty-state messages', () => {
    const { rerender } = render(<ResultsTable rows={[]} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('No rows were produced.')).toBeInTheDocument()
    rerender(<ResultsTable rows={[row('Doe, Jane')]} downloadUrl="/dl" onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by course/), { target: { value: 'zzz' } })
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  /** More than 100 rows are paged, with working next/previous buttons. */
  it('paginates past 100 rows', () => {
    const rows = Array.from({ length: 150 }, (_, i) => row(`Student ${i}`))
    render(<ResultsTable rows={rows} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(screen.queryByText('Student 120')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getByText('Student 120')).toBeInTheDocument()
  })

  /** The download link points at the job's xlsx and New report calls onReset. */
  it('links the download and resets', () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={[row('Doe, Jane')]} downloadUrl="/api/teacher_activity_report/j/download" onReset={onReset} />)
    expect(screen.getByRole('link', { name: /Download Excel/ })).toHaveAttribute('href', '/api/teacher_activity_report/j/download')
    fireEvent.click(screen.getByRole('button', { name: 'New report' }))
    expect(onReset).toHaveBeenCalled()
  })

  /** Each row has one cell per report column. */
  it('renders one cell per column', () => {
    render(<ResultsTable rows={[row('Doe, Jane')]} downloadUrl="/dl" onReset={vi.fn()} />)
    const dataRow = screen.getByText('Doe, Jane').closest('tr')
    expect(within(dataRow).getAllByRole('cell')).toHaveLength(10)
  })
})
