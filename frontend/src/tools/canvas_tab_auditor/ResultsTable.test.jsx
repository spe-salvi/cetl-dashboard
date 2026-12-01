import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

const ROWS = [
  { course_id: 1, sis_id: 'S-ALPHA', course_code: 'ALP101', course_name: 'Alpha', status: 'Yes', error: null },
  { course_id: 2, sis_id: 'S-BETA', course_code: 'BET101', course_name: 'Beta', status: 'No', error: null },
  { course_id: 3, sis_id: 'N/A', course_code: 'GAM101', course_name: 'Gamma', status: 'Error',
    error: 'Failed to check tabs for course 3' },
]

/** Renders the table with the sample rows and returns the reset spy. */
function renderTable(props = {}) {
  const onReset = vi.fn()
  render(<ResultsTable rows={ROWS} downloadUrl="/api/canvas_tab_auditor/j/download" onReset={onReset} {...props} />)
  return { onReset }
}

/** Returns the visible body rows of the results table. */
function bodyRows() {
  return within(screen.getByRole('table')).getAllByRole('row').slice(1)
}

describe('ResultsTable', () => {
  it('renders one row per course with column headers', () => {
    renderTable()
    const headers = screen.getAllByRole('columnheader').map(h => h.textContent)
    expect(headers).toEqual(['Status', 'Course', 'Code', 'SIS ID', 'Course ID', 'Error'])
    expect(bodyRows()).toHaveLength(3)
    expect(screen.getByText('3 of 3 courses')).toBeInTheDocument()
  })

  it('shows status badges and the error message', () => {
    renderTable()
    expect(screen.getByText('✓ Yes')).toBeInTheDocument()
    expect(screen.getByText('✗ No')).toBeInTheDocument()
    expect(screen.getByText('⚠ Error')).toBeInTheDocument()
    expect(screen.getByText('Failed to check tabs for course 3')).toBeInTheDocument()
  })

  it('filters by text across name, code, SIS ID, and course ID', async () => {
    const user = userEvent.setup()
    renderTable()
    const search = screen.getByPlaceholderText(/filter by course/i)
    await user.type(search, 'bet101')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Beta')).toBeInTheDocument()
    expect(screen.getByText('1 of 3 courses')).toBeInTheDocument()

    await user.clear(search)
    await user.type(search, '3')
    expect(screen.getByText('Gamma')).toBeInTheDocument()
  })

  it('filters by status', async () => {
    const user = userEvent.setup()
    renderTable()
    await user.selectOptions(screen.getByRole('combobox'), 'Error')
    expect(bodyRows()).toHaveLength(1)
    expect(screen.getByText('Gamma')).toBeInTheDocument()
  })

  it('shows an empty message when nothing matches', async () => {
    const user = userEvent.setup()
    renderTable()
    await user.type(screen.getByPlaceholderText(/filter by course/i), 'no such course')
    expect(screen.getByText('No rows match the current filters.')).toBeInTheDocument()
  })

  it('links to the Excel download and resets on New audit', async () => {
    const user = userEvent.setup()
    const { onReset } = renderTable()
    expect(screen.getByRole('link', { name: /download excel/i }))
      .toHaveAttribute('href', '/api/canvas_tab_auditor/j/download')
    await user.click(screen.getByRole('button', { name: 'New audit' }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })

  it('pages results 100 at a time', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 150 }, (_, i) => ({
      course_id: i + 1, sis_id: `S${i}`, course_code: `C${i}`, course_name: `Course ${i}`,
      status: 'Yes', error: null,
    }))
    renderTable({ rows: many })
    expect(bodyRows()).toHaveLength(100)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '←' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: '→' }))
    expect(bodyRows()).toHaveLength(50)
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '→' })).toBeDisabled()
  })

  it('returns to the first page when the filter changes', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 150 }, (_, i) => ({
      course_id: i + 1, sis_id: `S${i}`, course_code: `C${i}`, course_name: `Course ${i}`,
      status: 'Yes', error: null,
    }))
    renderTable({ rows: many })
    await user.click(screen.getByRole('button', { name: '→' }))
    await user.type(screen.getByPlaceholderText(/filter by course/i), 'Course')
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
  })
})
