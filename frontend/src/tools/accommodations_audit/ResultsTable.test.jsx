import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

const ROWS = [
  { user_id: 1, quiz_id: 10, has_accommodation: true, user_name: 'Smith, Jo', sis_user_id: 'S1',
    course_name: 'Ethics', quiz_title: 'Quiz 1', accommodation_type: 'extra_time', completed: true },
  { user_id: 2, quiz_id: 10, has_accommodation: false, user_name: 'Doe, Al', sis_user_id: 'S2',
    course_name: 'Ethics', quiz_title: 'Quiz 1', accommodation_type: 'extra_attempt', completed: false },
]

/** Counts the data rows currently shown in the table body. */
function bodyRows() {
  return within(screen.getAllByRole('rowgroup')[1]).getAllByRole('row')
}

describe('ResultsTable', () => {
  it('lists every row with its status and a download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/accommodations_audit/j/download" onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(2)
    expect(screen.getByText('✓ Yes')).toBeInTheDocument()
    expect(screen.getByText('✗ No')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download Excel/ }))
      .toHaveAttribute('href', '/api/accommodations_audit/j/download')
    expect(screen.getByText('2 of 2 rows')).toBeInTheDocument()
  })

  it('filters by free text', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by name/), { target: { value: 'smith' } })
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Smith, Jo')).toBeInTheDocument()
  })

  it('filters to rows missing the accommodation', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByDisplayValue('All statuses'), { target: { value: 'no' } })
    expect(screen.getByText('1 of 2 rows')).toBeInTheDocument()
    expect(screen.getByText('Doe, Al')).toBeInTheDocument()
  })

  it('filters by accommodation type', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByDisplayValue('All types'), { target: { value: 'extra_time' } })
    expect(screen.getByText('1 of 2 rows')).toBeInTheDocument()
  })

  it('says so when nothing matches, and New audit calls onReset', () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={onReset} />)
    expect(screen.getByText('No rows match the current filters.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Download Excel/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'New audit' }))
    expect(onReset).toHaveBeenCalled()
  })

  it('pages results 100 at a time', () => {
    const many = Array.from({ length: 150 }, (_, i) => ({ ...ROWS[0], user_id: i }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
  })
})
