import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ResultsTable from './ResultsTable.jsx'

/** Builds one result row with sensible defaults. */
function row(overrides = {}) {
  return {
    course_sis_id: 'ETH-101', course_id: 42, item_name: 'Syllabus', item_type: 'Page',
    item_url: 'https://canvas.test/courses/42/pages/syllabus', search_term: 'ohiolink',
    string_in: 'Description', num_appears: 2, ...overrides,
  }
}

const ROWS = [
  row(),
  row({ item_name: 'Week 1', item_type: 'Discussion', course_sis_id: 'PHL-212', item_url: '' }),
]

describe('ResultsTable', () => {
  it('renders one table row per match, linking item names to Canvas', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={vi.fn()} />)
    const body = screen.getAllByRole('rowgroup')[1]
    expect(within(body).getAllByRole('row')).toHaveLength(2)
    expect(screen.getByRole('link', { name: 'Syllabus' })).toHaveAttribute('href', ROWS[0].item_url)
    expect(screen.queryByRole('link', { name: 'Week 1' })).not.toBeInTheDocument()
    expect(screen.getByText('2 of 2 matches')).toBeInTheDocument()
  })

  it('offers the Excel download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/canvas_string_search/j/download" onReset={vi.fn()} />)
    expect(screen.getByRole('link', { name: /download excel/i }))
      .toHaveAttribute('href', '/api/canvas_string_search/j/download')
  })

  it('filters by text across item, course and term', async () => {
    const user = userEvent.setup()
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={vi.fn()} />)
    await user.type(screen.getByPlaceholderText(/filter by item/i), 'phl')
    expect(screen.getByText('1 of 2 matches')).toBeInTheDocument()
    expect(screen.getByText('Week 1')).toBeInTheDocument()
    expect(screen.queryByText('Syllabus')).not.toBeInTheDocument()
  })

  it('filters by item type', async () => {
    const user = userEvent.setup()
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={vi.fn()} />)
    await user.selectOptions(screen.getByRole('combobox'), 'Page')
    expect(screen.getByText('1 of 2 matches')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Syllabus' })).toBeInTheDocument()
  })

  it('says no matches were found for an empty result', () => {
    render(<ResultsTable rows={[]} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('No matches were found.')).toBeInTheDocument()
  })

  it('says nothing matches the filter when the filter hides every row', async () => {
    const user = userEvent.setup()
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={vi.fn()} />)
    await user.type(screen.getByPlaceholderText(/filter by item/i), 'zzz')
    expect(screen.getByText('No rows match the current filter.')).toBeInTheDocument()
  })

  it('pages results 100 at a time', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 150 }, (_, i) => row({ item_name: `Item ${i}` }))
    render(<ResultsTable rows={many} downloadUrl="/dl" onReset={vi.fn()} />)
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
    expect(screen.getByText('Item 0')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '→' }))
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    expect(screen.getByText('Item 149')).toBeInTheDocument()
    expect(screen.queryByText('Item 0')).not.toBeInTheDocument()
  })

  it('calls onReset from the New search button', async () => {
    const user = userEvent.setup()
    const onReset = vi.fn()
    render(<ResultsTable rows={ROWS} downloadUrl="/dl" onReset={onReset} />)
    await user.click(screen.getByRole('button', { name: 'New search' }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
