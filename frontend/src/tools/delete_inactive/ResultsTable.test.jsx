import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

/** One result row, as returned by GET /{job_id}/rows. */
function row(overrides = {}) {
  return {
    course_id: 1, sis_course_id: '202650-HST-105-A', course_name: 'History 105',
    enrollment_id: 1, user_id: 10, sis_user_id: 'S1', sis_section_id: 'SEC1',
    role: 'student', status: 'deleted', detail: '', timestamp: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

/** Renders the table with spy callbacks and returns them. */
function renderTable(props = {}) {
  const onReset = vi.fn()
  render(
    <ResultsTable
      rows={[]} rollbackUrl={null} downloadUrl={null} dryRun={false} onReset={onReset} {...props}
    />,
  )
  return { onReset }
}

/** The data rows of the table body (excluding the header). */
function bodyRows() {
  return within(screen.getAllByRole('rowgroup')[1]).getAllByRole('row')
}

describe('ResultsTable', () => {
  it('says nothing was targeted when there are no rows', () => {
    renderTable()
    expect(screen.getByText('No inactive enrollments were targeted for this term.')).toBeInTheDocument()
  })

  it('renders each row with a readable status label', () => {
    renderTable({ rows: [
      row({ enrollment_id: 1, status: 'deleted' }),
      row({ enrollment_id: 2, sis_user_id: 'S2', status: 'failed', detail: 'HTTP 400' }),
    ] })
    expect(bodyRows()).toHaveLength(2)
    expect(within(bodyRows()[0]).getByText('Deleted')).toBeInTheDocument()
    expect(within(bodyRows()[1]).getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('HTTP 400')).toBeInTheDocument()
  })

  it('labels dry-run rows as Would delete', () => {
    renderTable({ rows: [row({ status: 'targeted' })], dryRun: true })
    expect(within(bodyRows()[0]).getByText('Would delete')).toBeInTheDocument()
  })

  it('filters rows by free text', async () => {
    const user = userEvent.setup()
    renderTable({ rows: [row({ course_name: 'History 105' }), row({ enrollment_id: 2, course_name: 'Biology 200' })] })
    await user.type(screen.getByPlaceholderText(/Filter by course/), 'bio')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Biology 200')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 enrollments')).toBeInTheDocument()
  })

  it('says when a filter matches nothing', async () => {
    const user = userEvent.setup()
    renderTable({ rows: [row()] })
    await user.type(screen.getByPlaceholderText(/Filter by course/), 'zzz')
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  it('offers only the statuses present and filters by status', async () => {
    const user = userEvent.setup()
    renderTable({ rows: [row({ status: 'deleted' }), row({ enrollment_id: 2, status: 'failed' })] })
    const select = screen.getByRole('combobox')
    expect(within(select).queryByRole('option', { name: 'Would delete' })).not.toBeInTheDocument()
    await user.selectOptions(select, 'Failed')
    expect(bodyRows()).toHaveLength(1)
    expect(within(bodyRows()[0]).getByText('Failed')).toBeInTheDocument()
  })

  it('pages results 100 at a time', async () => {
    const user = userEvent.setup()
    const rows = Array.from({ length: 150 }, (_, i) => row({ enrollment_id: i, sis_user_id: `S${i}` }))
    renderTable({ rows })
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
    expect(screen.getByRole('button', { name: '→' })).toBeDisabled()
  })

  it('links the rollback CSV (marked preview for a dry run) and the audit xlsx', () => {
    renderTable({
      rows: [row({ status: 'targeted' })], dryRun: true,
      rollbackUrl: '/api/delete_inactive/j/rollback', downloadUrl: '/api/delete_inactive/j/download',
    })
    expect(screen.getByRole('link', { name: /Rollback CSV \(preview\)/ }))
      .toHaveAttribute('href', '/api/delete_inactive/j/rollback')
    expect(screen.getByRole('link', { name: /Audit xlsx/ }))
      .toHaveAttribute('href', '/api/delete_inactive/j/download')
  })

  it('hides the rollback link when none is available', () => {
    renderTable({ downloadUrl: '/api/delete_inactive/j/download' })
    expect(screen.queryByRole('link', { name: /Rollback/ })).not.toBeInTheDocument()
  })

  it('calls onReset from the New run button', async () => {
    const user = userEvent.setup()
    const { onReset } = renderTable()
    await user.click(screen.getByRole('button', { name: 'New run' }))
    expect(onReset).toHaveBeenCalled()
  })
})
