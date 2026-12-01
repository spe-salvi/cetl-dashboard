import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

const ROWS = [
  { assignment_id: 1, course_id: 'THE-101-OL-A', assignment_name: 'Essay 1', clarity_type: 'Writing Clarity' },
  { assignment_id: 2, course_id: 'BUS-601-OL-B', assignment_name: 'Case Study', clarity_type: 'Standard Clarity' },
  { assignment_id: 3, course_id: null, assignment_name: 'Reflection', clarity_type: 'Writing Clarity' },
]

/** Returns the table's body rows (skipping the header row). */
function bodyRows() {
  return screen.getAllByRole('row').slice(1)
}

describe('ResultsTable', () => {
  /** Every row renders, with the count, download link and New scan button. */
  it('renders rows, count and download link', () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl="/api/tii_clarity_courses/j/download" onReset={onReset} />)
    expect(bodyRows()).toHaveLength(3)
    expect(screen.getByText('3 of 3 assignments')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download Excel/ })).toHaveAttribute('href', '/api/tii_clarity_courses/j/download')
    fireEvent.click(screen.getByRole('button', { name: 'New scan' }))
    expect(onReset).toHaveBeenCalled()
  })

  /** A missing SIS course id shows as a dash. */
  it('shows a dash for empty values', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    expect(within(bodyRows()[2]).getByText('—')).toBeInTheDocument()
  })

  /** The text filter matches course id or assignment name, case-insensitively. */
  it('filters by course or assignment text', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by course or assignment/), { target: { value: 'bus-601' } })
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Case Study')).toBeInTheDocument()
    expect(screen.getByText('1 of 3 assignments')).toBeInTheDocument()
  })

  /** The type dropdown keeps only the chosen Clarity type. */
  it('filters by Clarity type', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Writing Clarity' } })
    expect(bodyRows()).toHaveLength(2)
    expect(screen.queryByText('Case Study')).not.toBeInTheDocument()
  })

  /** A filter with no matches says so instead of showing an empty table. */
  it('shows a no-match message', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by course or assignment/), { target: { value: 'zzz' } })
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  /** No rows at all shows the none-found message and no download link when there is no URL. */
  it('shows the empty message with no rows', () => {
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No Turnitin Clarity assignments were found.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Download Excel/ })).not.toBeInTheDocument()
  })

  /** More than 100 rows are split into pages with working next/previous buttons. */
  it('paginates past 100 rows', () => {
    const many = Array.from({ length: 150 }, (_, i) => ({
      assignment_id: i, course_id: `C-${i}`, assignment_name: `A ${i}`, clarity_type: 'Writing Clarity',
    }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '→' })).toBeDisabled()
  })
})
