import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

/** Builds one result row with sensible defaults. */
function row(id, overrides = {}) {
  return {
    id, name: `User ${id}`, sortable_name: `${id}, User`, login_id: `user${id}`,
    email: `user${id}@test.edu`, created_at: '2026-01-01T00:00:00Z', last_login: '', ...overrides,
  }
}

describe('ResultsTable', () => {
  /** Rows render under the expected column headers, with a dash for empty values. */
  it('renders rows and headers', () => {
    render(<ResultsTable rows={[row(1)]} downloadUrl="/dl" onReset={vi.fn()} />)
    for (const h of ['Name', 'Login ID', 'Email', 'Created', 'Last Login', 'Canvas ID']) {
      expect(screen.getByRole('columnheader', { name: h })).toBeInTheDocument()
    }
    const cells = within(screen.getAllByRole('row')[1]).getAllByRole('cell')
    expect(cells[0]).toHaveTextContent('User 1')
    expect(cells[4]).toHaveTextContent('—')
    expect(screen.getByText('1 of 1 users')).toBeInTheDocument()
  })

  /** An empty result says no users were found. */
  it('shows an empty message when there are no rows', () => {
    render(<ResultsTable rows={[]} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('No users without an SIS ID were found.')).toBeInTheDocument()
  })

  /** The filter narrows rows by name, login, or email and updates the count. */
  it('filters rows by name, login, or email', async () => {
    const rows = [row(1, { name: 'José Ñúñez' }), row(2, { email: 'other@x.edu' })]
    render(<ResultsTable rows={rows} downloadUrl="/dl" onReset={vi.fn()} />)
    await userEvent.type(screen.getByPlaceholderText(/Filter by/), 'ñúñez')
    expect(screen.getByText('José Ñúñez')).toBeInTheDocument()
    expect(screen.queryByText('User 2')).not.toBeInTheDocument()
    expect(screen.getByText('1 of 2 users')).toBeInTheDocument()

    await userEvent.clear(screen.getByPlaceholderText(/Filter by/))
    await userEvent.type(screen.getByPlaceholderText(/Filter by/), 'zzz')
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  /** More than 100 rows paginate, and the next button moves to page 2. */
  it('paginates past 100 rows', async () => {
    const rows = Array.from({ length: 150 }, (_, i) => row(i + 1))
    render(<ResultsTable rows={rows} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(101)
    await userEvent.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(51)
  })

  /** The download link points at the job's xlsx, and New report calls onReset. */
  it('links the download and resets on New report', async () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={[row(1)]} downloadUrl="/api/users_without_sis_id/j/download" onReset={onReset} />)
    expect(screen.getByRole('link', { name: /Download Excel/ }))
      .toHaveAttribute('href', '/api/users_without_sis_id/j/download')
    await userEvent.click(screen.getByRole('button', { name: 'New report' }))
    expect(onReset).toHaveBeenCalled()
  })
})
