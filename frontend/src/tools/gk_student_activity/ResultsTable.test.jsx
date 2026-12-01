import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

/** Builds one report row with sensible defaults. */
function row(overrides = {}) {
  return {
    sortable_name: 'Doe, Jane', sis_user_id: 'j1', email: 'jane@x.com',
    sis_course_id: '202710-THE-101-GK-A', course_name: 'Intro Theology',
    mom_email: 'mom@x.com', dad_email: 'dad@x.com', guardian_email: 'guardian@x.com', ...overrides,
  }
}

const ROWS = [
  row({ sortable_name: 'Alpha, Ann', email: 'ann@x.com' }),
  row({ sortable_name: 'Beta, Bob', email: 'bob@x.com' }),
  row({ sortable_name: 'Gamma, Gus', course_name: 'Writing', sis_course_id: '202710-ENG-101-GK-A' }),
]

/** Names in the table body, top to bottom. */
function bodyNames() {
  const [, ...bodyRows] = screen.getAllByRole('row')
  return bodyRows.map(r => within(r).getAllByRole('cell')[0].textContent)
}

describe('ResultsTable', () => {
  it('renders every row with column headers and a download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/gk_student_activity/j/download" onReset={vi.fn()} />)
    expect(screen.getByRole('columnheader', { name: 'Email' })).toBeInTheDocument()
    expect(bodyNames()).toEqual(['Alpha, Ann', 'Beta, Bob', 'Gamma, Gus'])
    expect(screen.getByText('3 of 3 students')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /download excel/i })).toHaveAttribute('href', '/api/gk_student_activity/j/download')
  })

  it('shows a dash for empty values', () => {
    render(<ResultsTable rows={[row({ email: null, sis_user_id: '' })]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getAllByText('—')).toHaveLength(2)
  })

  it('filters by name, email or course text', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    const search = screen.getByPlaceholderText(/filter by name/i)
    fireEvent.change(search, { target: { value: 'writing' } })
    expect(bodyNames()).toEqual(['Gamma, Gus'])
    expect(screen.getByText('1 of 3 students')).toBeInTheDocument()
    fireEvent.change(search, { target: { value: 'bob@' } })
    expect(bodyNames()).toEqual(['Beta, Bob'])
  })

  it('distinguishes an empty report from an over-narrow filter', () => {
    const { rerender } = render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('Every enrolled student has opened their GK course.')).toBeInTheDocument()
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

describe('ResultsTable parent columns', () => {
  it('shows the parent email columns', () => {
    render(<ResultsTable rows={[row()]} downloadUrl={null} onReset={() => {}} />)
    for (const label of ['Mom Email', 'Dad Email', 'Legal Guardian Email']) {
      expect(screen.getByRole('columnheader', { name: label })).toBeInTheDocument()
    }
    expect(screen.getByText('guardian@x.com')).toBeInTheDocument()
  })
})
