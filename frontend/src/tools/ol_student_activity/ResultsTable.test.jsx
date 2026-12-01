import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

/** Builds one report row with sensible defaults. */
function row(overrides = {}) {
  return {
    sortable_name: 'Doe, Jane', sis_user_id: 'j1', sis_course_id: '202530-THE-101-OL-A',
    course_name: 'Intro Theology', current_score: 95, failing: false, missing: 0, late: 0,
    page_views: 10, participations: 2, last_pageview: null, last_participation: null,
    level: 'undergrad', ...overrides,
  }
}

const ROWS = [
  row({ sortable_name: 'Alpha, Ann', failing: true, current_score: 45 }),
  row({ sortable_name: 'Beta, Bob', level: 'grad', sis_course_id: '202530-THE-601-OL-A' }),
  row({ sortable_name: 'Gamma, Gus', course_name: 'Writing', sis_course_id: '202530-ENG-101-OL-A' }),
]

/** Names in the table body, top to bottom. */
function bodyNames() {
  const [, ...bodyRows] = screen.getAllByRole('row')
  return bodyRows.map(r => within(r).getAllByRole('cell')[0].textContent)
}

describe('ResultsTable', () => {
  it('renders every row with column headers and a download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/ol_student_activity/j/download" onReset={vi.fn()} />)
    expect(screen.getByRole('columnheader', { name: 'Score' })).toBeInTheDocument()
    expect(bodyNames()).toEqual(['Alpha, Ann', 'Beta, Bob', 'Gamma, Gus'])
    expect(screen.getByText('3 of 3 students')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /download excel/i })).toHaveAttribute('href', '/api/ol_student_activity/j/download')
  })

  it('shows a dash for empty values', () => {
    render(<ResultsTable rows={[row()]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getAllByText('—')).toHaveLength(2)
  })

  it('filters by name or course text', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/filter by name/i), { target: { value: 'writing' } })
    expect(bodyNames()).toEqual(['Gamma, Gus'])
    expect(screen.getByText('1 of 3 students')).toBeInTheDocument()
  })

  it('filters by level', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'grad' } })
    expect(bodyNames()).toEqual(['Beta, Bob'])
  })

  it('shows only failing students when the box is checked', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.click(screen.getByLabelText('Failing only'))
    expect(bodyNames()).toEqual(['Alpha, Ann'])
  })

  it('distinguishes an empty report from an over-narrow filter', () => {
    const { rerender } = render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('No report rows were produced.')).toBeInTheDocument()
    rerender(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/filter by name/i), { target: { value: 'zzz' } })
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  it('paginates at 100 rows and resets to page 1 when the filter changes', () => {
    const many = Array.from({ length: 150 }, (_, i) => row({ sortable_name: `Student ${i}` }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(bodyNames()).toHaveLength(50)
    fireEvent.change(screen.getByPlaceholderText(/filter by name/i), { target: { value: 'Student' } })
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
  })

  it('calls onReset from the New report button', () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={onReset} />)
    fireEvent.click(screen.getByRole('button', { name: 'New report' }))
    expect(onReset).toHaveBeenCalled()
  })
})
