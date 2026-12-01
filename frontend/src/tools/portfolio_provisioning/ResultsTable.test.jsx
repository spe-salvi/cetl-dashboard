import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

/** Builds one result row with sensible defaults. */
function row(overrides = {}) {
  return {
    professor_query: 'jsmith', department_query: 'History', status: 'success',
    resolved_user: 'John Smith', resolved_department: 'History',
    course_code: 'P-jsmith', course_id: 999, error: null, ...overrides,
  }
}

const ROWS = [
  row(),
  row({ professor_query: 'smith', status: 'needs_review', resolved_user: null, course_code: null, course_id: null, error: "Professor 'smith' is ambiguous." }),
  row({ professor_query: 'nobody', status: 'failed', resolved_user: null, course_code: null, course_id: null, error: "No Canvas user matched 'nobody'." }),
]

/** Body rows of the rendered table (skipping the header row). */
function bodyRows() {
  return screen.getAllByRole('row').slice(1)
}

describe('ResultsTable', () => {
  it('renders a row per result with status labels and a dash for empty cells', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(3)
    expect(within(bodyRows()[0]).getByText('Success')).toBeInTheDocument()
    expect(within(bodyRows()[1]).getByText('Needs review')).toBeInTheDocument()
    expect(within(bodyRows()[1]).getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText('3 of 3 rows')).toBeInTheDocument()
  })

  it('links to the xlsx download when a URL is given', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/portfolio_provisioning/j/download" onReset={vi.fn()} />)
    expect(screen.getByRole('link', { name: /Results xlsx/ })).toHaveAttribute('href', '/api/portfolio_provisioning/j/download')
  })

  it('filters by text across professor, department and detail', async () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    await userEvent.type(screen.getByPlaceholderText(/Filter by/), 'ambiguous')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('1 of 3 rows')).toBeInTheDocument()
  })

  it('filters by status, offering only statuses present', async () => {
    render(<ResultsTable rows={ROWS.slice(0, 2)} downloadUrl={null} onReset={vi.fn()} />)
    const select = screen.getByRole('combobox')
    expect(within(select).queryByRole('option', { name: 'Failed' })).not.toBeInTheDocument()
    await userEvent.selectOptions(select, 'needs_review')
    expect(bodyRows()).toHaveLength(1)
    expect(within(bodyRows()[0]).getByText('smith')).toBeInTheDocument()
  })

  it('shows an empty message when there are no rows', () => {
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No rows were processed.')).toBeInTheDocument()
  })

  it('pages at 100 rows', async () => {
    const many = Array.from({ length: 150 }, (_, i) => row({ professor_query: `p${i}` }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
  })

  it('New run calls onReset', async () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={onReset} />)
    await userEvent.click(screen.getByRole('button', { name: 'New run' }))
    expect(onReset).toHaveBeenCalled()
  })
})
