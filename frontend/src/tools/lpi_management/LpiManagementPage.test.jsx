import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import LpiManagementPage from './LpiManagementPage.jsx'

const EMPTY_STORED = { nat_sci_core: null, section_master: null, history: [] }
const FULL_STORED = {
  nat_sci_core: { name: 'nat_sci_core.xlsx', size_bytes: 2048, uploaded_at: '2026-10-01T12:00:00+00:00' },
  section_master: { name: 'section_master.xlsx', size_bytes: 500, uploaded_at: '2026-10-01T12:00:00+00:00' },
  history: [{ name: 'evaluation_list_Fa25.csv', size_bytes: 100, uploaded_at: '2026-10-01T12:00:00+00:00' }],
}
const SUMMARY = {
  request_list_rows: 5,
  gaming_rows: 1,
  online_rows: 2,
  on_ground_rows: 2,
  multi_instructor_sections: 1,
  multi_instructor_rows: 3,
}

/** A minimal fetch Response stand-in with JSON body, headers, and blob. */
function fakeResponse({ ok = true, status = 200, body = {}, headers = {} } = {}) {
  return {
    ok,
    status,
    json: async () => body,
    blob: async () => new Blob(['zip']),
    headers: { get: (name) => headers[name] ?? null },
  }
}

/**
 * Replace fetch with a router: GET /files returns `stored`, and any other call is
 * answered by `handler(url, options)` (or a plain 200 when it returns nothing).
 */
function mockFetch(stored = EMPTY_STORED, handler = () => undefined) {
  const fetchMock = vi.fn(async (url, options = {}) => {
    if (url === '/api/lpi_management/files' && !options.method) return fakeResponse({ body: stored })
    return handler(url, options) ?? fakeResponse()
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** The calls fetch received for one URL + method. */
function callsTo(fetchMock, url, method) {
  return fetchMock.mock.calls.filter(([u, o = {}]) => u === url && o.method === method)
}

/** A File object to feed into the hidden file inputs. */
function file(name) {
  return new File(['data'], name)
}

beforeEach(() => {
  window.URL.createObjectURL = vi.fn(() => 'blob:fake')
  window.URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('LpiManagementPage', () => {
  it('loads the stored files list on mount and shows empty states', async () => {
    const fetchMock = mockFetch()
    render(<LpiManagementPage />)
    expect(fetchMock).toHaveBeenCalledWith('/api/lpi_management/files')
    expect(await screen.findAllByText('Nothing stored yet')).toHaveLength(2)
    expect(screen.getByText('No history files stored yet')).toBeInTheDocument()
  })

  it('shows stored files with Replace/Delete and lists history files', async () => {
    mockFetch(FULL_STORED)
    render(<LpiManagementPage />)
    expect(await screen.findAllByRole('button', { name: 'Replace' })).toHaveLength(2)
    expect(screen.getByText(/^evaluation_list_Fa25\.csv —/)).toBeInTheDocument()
    expect(screen.getByText(/2\.0 KB/)).toBeInTheDocument()
  })

  it('reports an error when the stored files list cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => fakeResponse({ ok: false, status: 500 })))
    render(<LpiManagementPage />)
    expect(await screen.findByText("Couldn't load stored files (500).")).toBeInTheDocument()
  })

  it('keeps Run disabled until both a Section Master and a Nat Sci Core are available', async () => {
    mockFetch()
    render(<LpiManagementPage />)
    const run = screen.getByRole('button', { name: 'Run & download' })
    await screen.findAllByText('Nothing stored yet')
    expect(run).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Section Master override'), { target: { files: [file('sm.xlsx')] } })
    expect(run).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Nat Sci Core override'), { target: { files: [file('nsc.xlsx')] } })
    expect(run).toBeEnabled()
    expect(screen.getByText('sm.xlsx')).toBeInTheDocument()
  })

  it('enables Run straight away when both files are stored', async () => {
    mockFetch(FULL_STORED)
    render(<LpiManagementPage />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Run & download' })).toBeEnabled())
  })

  it('posts only the override files to /run, then shows the summary and downloads the zip', async () => {
    const fetchMock = mockFetch(FULL_STORED, (url) => {
      if (url === '/api/lpi_management/run') {
        return fakeResponse({
          headers: {
            'X-Lpi-Summary': JSON.stringify(SUMMARY),
            'Content-Disposition': 'attachment; filename="lpi_management_request_lists.zip"',
          },
        })
      }
    })
    const user = userEvent.setup()
    render(<LpiManagementPage />)
    const run = screen.getByRole('button', { name: 'Run & download' })
    await waitFor(() => expect(run).toBeEnabled())

    fireEvent.change(screen.getByLabelText('Section Master override'), { target: { files: [file('override.xlsx')] } })
    fireEvent.change(screen.getByLabelText('Extra historical evaluation CSVs'), {
      target: { files: [file('a.csv'), file('b.csv')] },
    })
    await user.click(run)

    const [[, options]] = callsTo(fetchMock, '/api/lpi_management/run', 'POST')
    expect(options.body.get('section_master').name).toBe('override.xlsx')
    expect(options.body.has('nat_sci_core')).toBe(false)
    expect(options.body.getAll('history_files').map((f) => f.name)).toEqual(['a.csv', 'b.csv'])

    expect(await screen.findByText('Downloaded.')).toBeInTheDocument()
    expect(screen.getByText('5 section(s) in the Request List')).toBeInTheDocument()
    expect(screen.getByText('1 Gaming · 2 Online · 2 On-Ground')).toBeInTheDocument()
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled()
    expect(window.URL.createObjectURL).toHaveBeenCalled()
  })

  it('shows the server detail message when a run fails', async () => {
    mockFetch(FULL_STORED, (url) => {
      if (url === '/api/lpi_management/run') {
        return fakeResponse({ ok: false, status: 422, body: { detail: "Couldn't read Section Master file: bad" } })
      }
    })
    const user = userEvent.setup()
    render(<LpiManagementPage />)
    const run = screen.getByRole('button', { name: 'Run & download' })
    await waitFor(() => expect(run).toBeEnabled())
    await user.click(run)
    expect(await screen.findByText("Couldn't read Section Master file: bad")).toBeInTheDocument()
    expect(screen.queryByText('Downloaded.')).not.toBeInTheDocument()
  })

  it('uploads a stored Section Master to /files/section_master and refreshes the list', async () => {
    const fetchMock = mockFetch()
    render(<LpiManagementPage />)
    await screen.findAllByText('Nothing stored yet')

    fireEvent.change(screen.getByLabelText('Stored Section Master'), { target: { files: [file('sm.xlsx')] } })

    await waitFor(() => expect(callsTo(fetchMock, '/api/lpi_management/files/section_master', 'POST')).toHaveLength(1))
    const [[, options]] = callsTo(fetchMock, '/api/lpi_management/files/section_master', 'POST')
    expect(options.body.get('file').name).toBe('sm.xlsx')
    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([u, o]) => u === '/api/lpi_management/files' && !o)).toHaveLength(2),
    )
  })

  it('shows the server detail when a stored-file upload is rejected', async () => {
    mockFetch(EMPTY_STORED, (url) => {
      if (url === '/api/lpi_management/files/nat_sci_core') {
        return fakeResponse({ ok: false, status: 422, body: { detail: "Couldn't read Nat Sci Core file: bad" } })
      }
    })
    render(<LpiManagementPage />)
    await screen.findAllByText('Nothing stored yet')
    fireEvent.change(screen.getByLabelText('Stored Nat Sci Core list'), { target: { files: [file('nsc.xlsx')] } })
    expect(await screen.findByText("Couldn't read Nat Sci Core file: bad")).toBeInTheDocument()
  })

  it('uploads several history CSVs in one request', async () => {
    const fetchMock = mockFetch()
    render(<LpiManagementPage />)
    await screen.findAllByText('Nothing stored yet')
    fireEvent.change(screen.getByLabelText('Stored historical evaluation CSVs'), {
      target: { files: [file('evaluation_list_Fa25.csv'), file('evaluation_list_Sp26.csv')] },
    })
    await waitFor(() => expect(callsTo(fetchMock, '/api/lpi_management/files/history', 'POST')).toHaveLength(1))
    const [[, options]] = callsTo(fetchMock, '/api/lpi_management/files/history', 'POST')
    expect(options.body.getAll('files').map((f) => f.name)).toEqual([
      'evaluation_list_Fa25.csv',
      'evaluation_list_Sp26.csv',
    ])
  })

  it('deletes a stored history file by its URL-encoded name', async () => {
    const stored = {
      ...FULL_STORED,
      history: [{ name: 'eval list Fa25.csv', size_bytes: 10, uploaded_at: '2026-10-01T12:00:00+00:00' }],
    }
    const fetchMock = mockFetch(stored)
    const user = userEvent.setup()
    render(<LpiManagementPage />)
    await screen.findByText(/eval list Fa25\.csv/)
    const deleteButtons = screen.getAllByRole('button', { name: 'Delete' })
    await user.click(deleteButtons[deleteButtons.length - 1])
    expect(callsTo(fetchMock, '/api/lpi_management/files/history/eval%20list%20Fa25.csv', 'DELETE')).toHaveLength(1)
  })

  it('deletes the stored Nat Sci Core file', async () => {
    const fetchMock = mockFetch(FULL_STORED)
    const user = userEvent.setup()
    render(<LpiManagementPage />)
    await screen.findAllByRole('button', { name: 'Replace' })
    await user.click(screen.getAllByRole('button', { name: 'Delete' })[1])
    expect(callsTo(fetchMock, '/api/lpi_management/files/nat_sci_core', 'DELETE')).toHaveLength(1)
  })
})
