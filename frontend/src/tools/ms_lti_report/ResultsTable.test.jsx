import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

const ROWS = [
  { course_id: 'THE-101-OL-A', type_name: 'OneNote Tab' },
  { course_id: 'THE-101-OL-A', type_name: 'Office Item' },
  { course_id: 'PHI-201-A', type_name: 'OneNote Tab' },
]

/** Returns the table body rows (skipping the header row). */
function bodyRows() {
  return screen.getAllByRole('row').slice(1)
}

describe('ResultsTable', () => {
  /** Every row renders with its course and type, plus the match count and download link. */
  it('renders rows, count, and download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/ms_lti_report/j/download" onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(3)
    expect(within(bodyRows()[2]).getByText('PHI-201-A')).toBeInTheDocument()
    expect(screen.getByText('3 of 3 matches')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download Excel/ })).toHaveAttribute('href', '/api/ms_lti_report/j/download')
  })

  /** Typing in the search box filters rows by course id. */
  it('filters by course text', async () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    await userEvent.type(screen.getByPlaceholderText('Filter by course…'), 'phi')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('1 of 3 matches')).toBeInTheDocument()
  })

  /** The type dropdown lists each detected type once and filters by it. */
  it('filters by detected type', async () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    const select = screen.getByRole('combobox')
    expect(within(select).getAllByRole('option').map(o => o.textContent))
      .toEqual(['All detected types', 'Office Item', 'OneNote Tab'])
    await userEvent.selectOptions(select, 'Office Item')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Office Item', { selector: 'span' })).toBeInTheDocument()
  })

  /** An empty result shows the "nothing found" message and no download link when none is given. */
  it('shows an empty message with no rows', () => {
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No Microsoft OneNote/Office 365 usage was found.')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  /** A filter matching nothing says so, distinct from an empty result. */
  it('shows a no-match message when the filter excludes everything', async () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    await userEvent.type(screen.getByPlaceholderText('Filter by course…'), 'zzz')
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  /** A row with no SIS course id shows a dash instead of blank. */
  it('shows a dash for a missing course id', () => {
    render(<ResultsTable rows={[{ course_id: null, type_name: 'OneNote Tab' }]} downloadUrl={null} onReset={vi.fn()} />)
    expect(within(bodyRows()[0]).getByText('—')).toBeInTheDocument()
  })

  /** More than 100 rows paginate, and the next button moves to page 2. */
  it('paginates past 100 rows', async () => {
    const many = Array.from({ length: 150 }, (_, i) => ({ course_id: `C-${i}`, type_name: 'OneNote Tab' }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(bodyRows()).toHaveLength(50)
  })

  /** The New scan button calls onReset. */
  it('New scan calls onReset', async () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={onReset} />)
    await userEvent.click(screen.getByRole('button', { name: 'New scan' }))
    expect(onReset).toHaveBeenCalled()
  })
})
