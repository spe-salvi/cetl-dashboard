import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

const COURSES = [
  { course_id: 1, course_code: 'BUS-601', course_name: 'Business Ethics', succeeded: true, error: null },
  { course_id: 2, course_code: 'THE-101', course_name: 'Theology', succeeded: false, error: 'Canvas error 500: boom' },
]

describe('ResultsTable', () => {
  it('lists each course with its status and error detail', () => {
    render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByRole('heading', { name: 'Course results (2)' })).toBeInTheDocument()
    const rows = screen.getAllByRole('row').slice(1)
    expect(within(rows[0]).getByText('Business Ethics')).toBeInTheDocument()
    expect(within(rows[0]).getByText('Exported')).toBeInTheDocument()
    expect(within(rows[0]).getByText('—')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Failed')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Canvas error 500: boom')).toBeInTheDocument()
  })

  it('offers the archive download when there is one', () => {
    render(<ResultsTable courses={COURSES} downloadUrl="/api/gradebook_export/j1/download" onReset={vi.fn()} />)
    expect(screen.getByRole('link', { name: /Download archive/ }))
      .toHaveAttribute('href', '/api/gradebook_export/j1/download')
  })

  it('hides the download link when no archive was produced', () => {
    render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('shows an empty message instead of a table when there are no courses', () => {
    render(<ResultsTable courses={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No courses were found for this term.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('starts a new run from the header button', async () => {
    const user = userEvent.setup()
    const onReset = vi.fn()
    render(<ResultsTable courses={COURSES} downloadUrl={null} onReset={onReset} />)
    await user.click(screen.getByRole('button', { name: 'Start new run' }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
