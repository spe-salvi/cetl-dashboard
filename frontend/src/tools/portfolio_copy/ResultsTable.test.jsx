import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

const ROWS = [
  { source_id: 1, source_code: 'P-SMITH', dest_id: 900, success: true, error: null, email: 'jsmith@x.edu' },
  { source_id: 2, source_code: 'P-JONES', dest_id: 901, success: false, error: 'Created empty course 901 but the content copy failed', email: 'ajones@x.edu' },
  { source_id: null, source_code: null, dest_id: null, success: false, error: 'No portfolio found', email: 'nobody@x.edu' },
]

/** Renders the table with default props. */
function renderTable(props = {}) {
  const onReset = vi.fn()
  render(<ResultsTable rows={ROWS} isSearchMode={false} downloadUrl="/api/portfolio_copy/j/download" onReset={onReset} {...props} />)
  return { onReset }
}

/** Returns the table body rows (excluding the header). */
function bodyRows() {
  return screen.getAllByRole('row').slice(1)
}

describe('ResultsTable', () => {
  it('renders one row per result with status badges and a download link', () => {
    renderTable()
    expect(bodyRows()).toHaveLength(3)
    expect(screen.getByText('P-SMITH')).toBeInTheDocument()
    expect(bodyRows().filter(r => within(r).queryByText('Failed'))).toHaveLength(2)
    expect(screen.getByRole('link', { name: /results xlsx/i })).toHaveAttribute('href', '/api/portfolio_copy/j/download')
  })

  it('shows a Replaces column with the old course IDs only for overwrite runs', () => {
    const rows = [{ ...ROWS[0], deleted_ids: [501, 502] }]
    const { unmount } = render(<ResultsTable rows={rows} isSearchMode downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.queryByRole('columnheader', { name: 'Replaces' })).not.toBeInTheDocument()
    unmount()
    render(<ResultsTable rows={rows} isSearchMode overwrite downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByRole('columnheader', { name: 'Replaces' })).toBeInTheDocument()
    expect(screen.getByText('501, 502')).toBeInTheDocument()
  })

  it('shows the email column only in search mode', () => {
    const { unmount } = render(<ResultsTable rows={ROWS} isSearchMode={false} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.queryByRole('columnheader', { name: 'Email' })).not.toBeInTheDocument()
    unmount()
    renderTable({ isSearchMode: true })
    expect(screen.getByRole('columnheader', { name: 'Email' })).toBeInTheDocument()
    expect(screen.getByText('nobody@x.edu')).toBeInTheDocument()
  })

  it('filters by text and by status', async () => {
    const user = userEvent.setup()
    renderTable()
    await user.type(screen.getByPlaceholderText(/filter by/i), 'jones')
    expect(bodyRows()).toHaveLength(1)
    expect(within(bodyRows()[0]).getByText('P-JONES')).toBeInTheDocument()

    await user.clear(screen.getByPlaceholderText(/filter by/i))
    await user.selectOptions(screen.getByRole('combobox'), 'success')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('1 of 3 rows')).toBeInTheDocument()
  })

  it('says when nothing was processed', () => {
    renderTable({ rows: [] })
    expect(screen.getByText('No portfolios were processed.')).toBeInTheDocument()
  })

  it('pages results 100 at a time', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 150 }, (_, i) => ({ source_id: i, source_code: `P-${i}`, dest_id: i, success: true, error: null }))
    renderTable({ rows: many })
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
  })

  it('New run calls onReset', async () => {
    const user = userEvent.setup()
    const { onReset } = renderTable()
    await user.click(screen.getByRole('button', { name: 'New run' }))
    expect(onReset).toHaveBeenCalled()
  })
})
