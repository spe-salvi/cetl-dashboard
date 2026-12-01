import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PreviewPanel from './PreviewPanel.jsx'
import ProgressView from './ProgressView.jsx'
import ResultsTable from './ResultsTable.jsx'

const ANN = { id: 1, name: 'Ann Able', sortable_name: 'Able, Ann', sis_user_id: 'S1', login_id: 'aable' }
const BOB = { id: 2, name: 'Bob Brown', sortable_name: null, sis_user_id: null, login_id: null }

describe('PreviewPanel', () => {
  it('shows the counts and who will get a blank', () => {
    render(<PreviewPanel preview={{
      assignment: { id: 20, name: 'Paper 1', html_url: 'https://canvas.test/a/20' },
      student_count: 3, targets: [ANN], omitted: [BOB], already_submitted: [],
    }} />)
    expect(screen.getByRole('link', { name: 'Paper 1' })).toHaveAttribute('href', 'https://canvas.test/a/20')
    expect(screen.getByText('will get a blank').previousSibling).toHaveTextContent('1')
    expect(screen.getByText('Able, Ann')).toBeInTheDocument()
    expect(screen.getByText('id 1 · SIS S1 · aable')).toBeInTheDocument()
    // Nulls fall back to the plain name with no SIS/login.
    expect(screen.getByText('Bob Brown')).toBeInTheDocument()
    expect(screen.getByText('Nobody has submitted yet.')).toBeInTheDocument()
  })
})

describe('ProgressView', () => {
  it('shows progress while running', () => {
    render(<ProgressView progress={{ completed: 1, total: 4, pct: 25, desc: 'Uploading blanks (1/4)' }}
      stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Uploading blanks…')).toBeInTheDocument()
    expect(screen.getByText('1 / 4')).toBeInTheDocument()
  })

  it('shows counts and warnings when done', () => {
    render(<ProgressView progress={{ completed: 2, total: 2, pct: 100, desc: 'Complete' }}
      stats={{ counts: { uploaded: 1, failed: 1, skipped: 2 } }}
      warnings={['1 upload(s) failed. See the results for detail.']} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Upload complete')).toBeInTheDocument()
    expect(screen.getByText('1 upload(s) failed. See the results for detail.')).toBeInTheDocument()
    expect(screen.getByText('skipped').previousSibling).toHaveTextContent('2')
  })

  it('shows the error with a Start over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={{}} stats={null} error="Assignment does not accept file uploads" onReset={onReset} />)
    expect(screen.getByText('Upload failed')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '← Start over' }))
    expect(onReset).toHaveBeenCalled()
  })
})

describe('ResultsTable', () => {
  const ROWS = [
    { student_id: 1, name: 'Ann Able', sortable_name: 'Able, Ann', sis_user_id: 'S1', status: 'uploaded',
      detail: null, submitted_at: '2026-10-27T10:00:00Z' },
    { student_id: 2, name: 'Bob Brown', sortable_name: null, sis_user_id: null, status: 'failed',
      detail: 'Canvas API error 400', submitted_at: null },
    { student_id: 3, name: 'Cat Cole', sortable_name: 'Cole, Cat', sis_user_id: 'S3', status: 'skipped',
      detail: 'Submitted since the preview', submitted_at: null },
  ]

  it('lists every student with a status and the download link', () => {
    render(<ResultsTable rows={ROWS} downloadUrl="/api/upload_blanks/j/download" onReset={vi.fn()} />)
    expect(screen.getByText('3 of 3 students')).toBeInTheDocument()
    expect(screen.getByText('Bob Brown')).toBeInTheDocument()
    expect(within(screen.getByRole('table')).getByText('Failed')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '↓ Download Excel' })).toHaveAttribute('href', '/api/upload_blanks/j/download')
  })

  it('filters by status and text', async () => {
    const user = userEvent.setup()
    render(<ResultsTable rows={ROWS} downloadUrl={null} onReset={vi.fn()} />)
    await user.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'skipped')
    expect(screen.getByText('1 of 3 students')).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'all')
    await user.type(screen.getByPlaceholderText(/Filter by student/), 'S1')
    expect(screen.getByText('1 of 3 students')).toBeInTheDocument()
  })

  it('says so when nobody needed a blank', () => {
    render(<ResultsTable rows={[]} downloadUrl={null} onReset={vi.fn()} />)
    expect(screen.getByText('Nobody needed a blank.')).toBeInTheDocument()
  })
})
