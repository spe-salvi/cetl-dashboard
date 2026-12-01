import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

/** Makes one result row, with any fields overridden. */
function row(id, overrides = {}) {
  return {
    course_id: id, sis_course_id: `202610-PHL-${id}`, name: `Course ${id}`,
    previous_state: 'unpublished', action: 'publish', status: 'success',
    detail: '', timestamp: '2026-01-01T00:00:00Z', ...overrides,
  }
}

/** Returns the table's body rows (skipping the header). */
function bodyRows() {
  return within(screen.getAllByRole('rowgroup')[1]).getAllByRole('row')
}

describe('ResultsTable', () => {
  it('renders one row per course with readable status labels', () => {
    render(
      <ResultsTable
        rows={[row(1), row(2, { status: 'failed', detail: 'has submissions' }), row(3, { status: 'dry_run' })]}
        downloadUrl="/api/publish_courses/abc/download" onReset={vi.fn()}
      />,
    )
    const rows = bodyRows()
    expect(rows).toHaveLength(3)
    expect(within(rows[1]).getByText('has submissions')).toBeInTheDocument()
    expect(within(rows[1]).getByText('Failed')).toBeInTheDocument()
    expect(within(rows[2]).getByText('Would apply')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /download excel/i }))
      .toHaveAttribute('href', '/api/publish_courses/abc/download')
  })

  it('filters by text and by status', async () => {
    const user = userEvent.setup()
    render(
      <ResultsTable
        rows={[row(1, { name: 'Ethics' }), row(2, { name: 'Logic', status: 'skipped' })]}
        downloadUrl={null} onReset={vi.fn()}
      />,
    )
    await user.type(screen.getByPlaceholderText(/filter by course/i), 'ethic')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('1 of 2 courses')).toBeInTheDocument()

    await user.clear(screen.getByPlaceholderText(/filter by course/i))
    await user.selectOptions(screen.getByRole('combobox'), 'skipped')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Logic')).toBeInTheDocument()
  })

  it('only offers status filters that occur in the results', () => {
    render(<ResultsTable rows={[row(1)]} downloadUrl={null} onReset={vi.fn()} />)
    const options = within(screen.getByRole('combobox')).getAllByRole('option').map(o => o.textContent)
    expect(options).toEqual(['All statuses', 'Success'])
  })

  it('explains an empty run', () => {
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText(/no courses matched/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /download/i })).not.toBeInTheDocument()
  })

  it('paginates at 100 rows', async () => {
    const user = userEvent.setup()
    const rows = Array.from({ length: 150 }, (_, i) => row(i + 1))
    render(<ResultsTable rows={rows} downloadUrl={null} onReset={vi.fn()} />)
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
  })

  it('New run calls onReset', async () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={onReset} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'New run' }))
    expect(onReset).toHaveBeenCalled()
  })
})
