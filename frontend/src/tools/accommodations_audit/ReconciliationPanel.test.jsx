import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ReconciliationPanel from './ReconciliationPanel.jsx'

/** One reconciliation finding with sensible defaults. */
function finding(kind, extra = {}) {
  return {
    kind, accommodation_type: 'extra_time', student_id: 'S1', student_name: 'Jo Smith',
    course_key: 'PHL-212-OL-C', course_id: 1, course_name: 'Ethics', quiz_id: 10,
    quiz_title: 'Quiz 1', request_id: 'R1', note: null, ...extra,
  }
}

const COMPARISON = {
  findings: [
    finding('ok'),
    finding('missing', { student_id: 'S2', student_name: 'Al Doe' }),
    finding('unmatched_student', { student_id: 'S3', student_name: 'Cy Lee', note: 'No Canvas rows' }),
  ],
  summary: {
    approved_canvas_relevant: 3, ok: 1, missing: 1, extra: 0,
    ambiguous_course: 0, unmatched_student: 1, course_not_in_scope: 0,
  },
  gold_standard_load: { total_rows: 10, approved_rows: 8, canvas_relevant_rows: 3, unparseable_course_rows: 0 },
  scope: { mode: 'term', report_rows_total: 5, report_rows_compared: 3, report_rows_out_of_scope: 2, unresolved_course_keys: [] },
  report_filename: 'approved.xlsx',
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ReconciliationPanel', () => {
  it('shows the automatic comparison: file name, scope, and summary counts', () => {
    render(<ReconciliationPanel jobId="j1" comparison={COMPARISON} />)
    expect(screen.getByText('approved.xlsx')).toBeInTheDocument()
    expect(screen.getByText(/Compared 3 of 5 report rows/)).toBeInTheDocument()
    expect(screen.getByText(/the other 2 fall outside this search/)).toBeInTheDocument()
    expect(screen.getByText('Needs review')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Run reconciliation' })).not.toBeInTheDocument()
  })

  it('lists only findings that need attention by default', () => {
    render(<ReconciliationPanel jobId="j1" comparison={COMPARISON} />)
    expect(screen.getByText('Al Doe')).toBeInTheDocument()
    expect(screen.getByText('Cy Lee')).toBeInTheDocument()
    expect(screen.queryByText('Jo Smith')).not.toBeInTheDocument()
    expect(screen.getByText('2 of 3')).toBeInTheDocument()
  })

  it('can show all findings, or one kind', () => {
    render(<ReconciliationPanel jobId="j1" comparison={COMPARISON} />)
    const select = screen.getByDisplayValue('Needs attention')
    fireEvent.change(select, { target: { value: 'all' } })
    expect(screen.getByText('Jo Smith')).toBeInTheDocument()
    fireEvent.change(select, { target: { value: 'missing' } })
    expect(screen.getByText('1 of 3')).toBeInTheDocument()
    expect(screen.getByText('Al Doe')).toBeInTheDocument()
  })

  it('filters findings by text', () => {
    render(<ReconciliationPanel jobId="j1" comparison={COMPARISON} />)
    fireEvent.change(screen.getByPlaceholderText(/Filter by student/), { target: { value: 's3' } })
    expect(screen.getByText('1 of 3')).toBeInTheDocument()
  })

  it('without a stored comparison, uploads a file to /reconcile and shows the result', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => COMPARISON })
    vi.stubGlobal('fetch', fetchMock)
    const { container } = render(<ReconciliationPanel jobId="j1" comparison={null} />)

    expect(screen.getByText(/No report was uploaded when this audit ran/)).toBeInTheDocument()
    const run = screen.getByRole('button', { name: 'Run reconciliation' })
    expect(run).toBeDisabled()

    const file = new File(['x'], 'one_off.xlsx')
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } })
    expect(screen.getByText('one_off.xlsx')).toBeInTheDocument()
    fireEvent.click(run)

    await waitFor(() => expect(screen.getByText('2 of 3')).toBeInTheDocument())
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/accommodations_audit/j1/reconcile')
    expect(init.method).toBe('POST')
    expect(init.body.get('gold_standard_file')).toBe(file)
    expect(screen.getByRole('button', { name: 'Upload a different report' })).toBeInTheDocument()
  })

  it('shows the server error when a one-off upload is rejected', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 422, json: async () => ({ detail: 'Could not read the uploaded file as an Excel workbook.' }),
    }))
    const { container } = render(<ReconciliationPanel jobId="j1" comparison={null} />)
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(['x'], 'bad.xlsx')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Run reconciliation' }))
    expect(await screen.findByText('Could not read the uploaded file as an Excel workbook.')).toBeInTheDocument()
  })

  it('shows split-test possible matches under Needs attention with a readable type', () => {
    const comparison = {
      ...COMPARISON,
      findings: [finding('possible_match', {
        accommodation_type: 'split_test', quiz_title: 'Midterm copy',
        note: "Assigned only to this student, but the title doesn't say which part.",
      })],
      summary: { ...COMPARISON.summary, ok: 0, missing: 0, unmatched_student: 0, possible_match: 1 },
    }
    render(<ReconciliationPanel jobId="j1" comparison={comparison} />)
    const row = screen.getByText('Midterm copy').closest('tr')
    expect(row).toHaveTextContent('Possible match')
    expect(row).toHaveTextContent('Split test')
    expect(screen.getByText('Needs review').previousSibling).toHaveTextContent('1')
  })
})
