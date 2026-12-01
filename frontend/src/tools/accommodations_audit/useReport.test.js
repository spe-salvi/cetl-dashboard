import { renderHook, act, waitFor } from '@testing-library/react'
import { useReport } from './useReport.js'

/** Builds a minimal fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const INFO = {
  filename: 'approved.xlsx', uploaded_at: '2026-10-01T12:00:00+00:00', size_bytes: 10,
  total_rows: 5, approved_rows: 4, canvas_relevant_rows: 2, unparseable_course_rows: 0,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useReport', () => {
  it('loads the stored report on mount', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ report: INFO }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useReport())
    await waitFor(() => expect(result.current.loaded).toBe(true))
    expect(fetchMock).toHaveBeenCalledWith('/api/accommodations_audit/report')
    expect(result.current.report).toEqual(INFO)
  })

  it('treats { report: null } as no report stored', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ report: null })))
    const { result } = renderHook(() => useReport())
    await waitFor(() => expect(result.current.loaded).toBe(true))
    expect(result.current.report).toBeNull()
    expect(result.current.error).toBe('')
  })

  it('uploads the file as multipart field "file" and keeps the returned info', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ report: null }))
      .mockResolvedValueOnce(jsonResponse(INFO))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useReport())
    await waitFor(() => expect(result.current.loaded).toBe(true))

    const file = new File(['x'], 'approved.xlsx')
    await act(() => result.current.upload(file))

    const [url, init] = fetchMock.mock.calls[1]
    expect(url).toBe('/api/accommodations_audit/report')
    expect(init.method).toBe('POST')
    expect(init.body.get('file')).toBe(file)
    expect(result.current.report).toEqual(INFO)
    expect(result.current.busy).toBe(false)
  })

  it('shows the server detail when an upload is rejected', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ report: null }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Expected an .xlsx file.' }, { ok: false, status: 422 })))
    const { result } = renderHook(() => useReport())
    await waitFor(() => expect(result.current.loaded).toBe(true))
    await act(() => result.current.upload(new File(['x'], 'a.csv')))
    expect(result.current.error).toBe('Expected an .xlsx file.')
    expect(result.current.report).toBeNull()
  })

  it('remove sends DELETE and clears the report', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ report: INFO }))
      .mockResolvedValueOnce(jsonResponse({ deleted: true }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useReport())
    await waitFor(() => expect(result.current.report).toEqual(INFO))
    await act(() => result.current.remove())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/accommodations_audit/report', { method: 'DELETE' })
    expect(result.current.report).toBeNull()
  })
})
