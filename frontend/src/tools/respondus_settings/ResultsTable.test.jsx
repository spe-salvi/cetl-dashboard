import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsTable from './ResultsTable.jsx'

/** Builds one Course Summary row with every flag off unless overridden. */
function row(overrides) {
  return {
    sis_course_id: 'X', course_name: 'X', any_present: false, tab_enabled: false,
    has_page: false, has_file: false, has_link: false, has_classic_quiz: false, has_new_quiz: false,
    ...overrides,
  }
}

const ROWS = [
  row({ sis_course_id: 'THE-101', course_name: 'Theology', any_present: true, tab_enabled: true }),
  row({ sis_course_id: 'BIO-200', course_name: 'Biology', any_present: true, tab_enabled: false, has_page: true }),
  row({ sis_course_id: 'MTH-300', course_name: 'Math' }),
]

/** Number of body rows currently shown in the table. */
function bodyRowCount() {
  return within(screen.getAllByRole('rowgroup')[1]).getAllByRole('row').length
}

describe('ResultsTable', () => {
  it('renders a row per course with the count and download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/respondus_settings/j/download" onReset={vi.fn()} />)
    expect(screen.getByText('Theology')).toBeInTheDocument()
    expect(screen.getByText('3 of 3 courses')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download Excel/ }))
      .toHaveAttribute('href', '/api/respondus_settings/j/download')
    expect(bodyRowCount()).toBe(3)
  })

  it('says when the audit read Canvas Beta, and nothing on Live', () => {
    const { unmount } = render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()}
      instance={{ key: 'beta', label: 'Beta', host: 'school.beta.instructure.com' }} />)
    expect(screen.getByRole('note')).toHaveTextContent('Canvas Beta (school.beta.instructure.com), not live.')
    unmount()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} instance={{ key: 'live', label: 'Live' }} />)
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('filters by course name or SIS ID text', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Filter by course or SIS ID'), { target: { value: 'bio-2' } })
    expect(screen.getByText('Biology')).toBeInTheDocument()
    expect(screen.queryByText('Theology')).not.toBeInTheDocument()
    expect(screen.getByText('1 of 3 courses')).toBeInTheDocument()
  })

  it('"Nothing present" keeps only courses with no Respondus setup', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'missing_any' } })
    expect(screen.getByText('Math')).toBeInTheDocument()
    expect(bodyRowCount()).toBe(1)
  })

  it('"Tab not enabled" keeps only courses with the tab hidden', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'tab_off' } })
    expect(screen.queryByText('Theology')).not.toBeInTheDocument()
    expect(screen.getByText('2 of 3 courses')).toBeInTheDocument()
  })

  it('shows an empty-state message when nothing matches', () => {
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Filter by course or SIS ID'), { target: { value: 'zzz' } })
    expect(screen.getByText('No rows match the current filters.')).toBeInTheDocument()
  })

  it('pages through more than 100 rows', () => {
    const many = Array.from({ length: 150 }, (_, i) => row({ sis_course_id: `S${i}`, course_name: `C${i}` }))
    render(<ResultsTable rows={many} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(bodyRowCount()).toBe(100)
    fireEvent.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(bodyRowCount()).toBe(50)
  })

  it('New audit calls onReset', () => {
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={onReset} />)
    fireEvent.click(screen.getByRole('button', { name: 'New audit' }))
    expect(onReset).toHaveBeenCalled()
  })
})
