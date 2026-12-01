import { renderHook, act, waitFor } from '@testing-library/react'
import { useUploadBlanks, JOB_STATE } from './useUploadBlanks.js'
import { formatDetail, getJSON } from './api.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Records the URL and registers the instance. */
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  /** Marks the stream closed. */
  close() { this.closed = true }
  /** Delivers one fake server event. */
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

const jsonResponse = (body, { ok = true, status = 200 } = {}) => ({ ok, status, json: async () => body })
const ROWS = [{ student_id: 1, sortable_name: 'Able, Ann', status: 'uploaded' }]
const PAYLOAD = { course_id: 10, assignment_id: 20, omit_ids: [], student_ids: [1] }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('api helpers', () => {
  it('formatDetail joins pydantic error lists', () => {
    expect(formatDetail([{ msg: 'A' }, { msg: 'B' }])).toBe('A B')
    expect(formatDetail('plain')).toBe('plain')
  })

  it('getJSON leaves out empty query values and throws the server message', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ detail: 'nope' }, { ok: false, status: 502 }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getJSON('/x', { query: 'a', term_id: '' })).rejects.toThrow('nope')
    expect(fetchMock).toHaveBeenCalledWith('/x?query=a', undefined)
  })
})

describe('useUploadBlanks', () => {
  it('posts the upload, streams progress and warnings, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useUploadBlanks())

    await act(() => result.current.startUpload(PAYLOAD))
    expect(fetchMock).toHaveBeenCalledWith('/api/upload_blanks', expect.objectContaining({
      method: 'POST', body: JSON.stringify(PAYLOAD),
    }))
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/upload_blanks/job-1/stream')

    act(() => es.emit('progress', { completed: 1, total: 2, pct: 50, desc: 'Uploading blanks (1/2)' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 2, pct: 50, desc: 'Uploading blanks (1/2)' })
    act(() => es.emit('warning', { message: '1 upload(s) failed.' }))

    act(() => es.emit('result', { result: { stats: { counts: { uploaded: 1, failed: 1, skipped: 0 } } } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/upload_blanks/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats.counts.uploaded).toBe(1)
    expect(result.current.warnings).toEqual(['1 upload(s) failed.'])
    expect(result.current.downloadUrl).toBe('/api/upload_blanks/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('routes a 422 list to the form as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'student_ids'], msg: 'List should have at least 1 item' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useUploadBlanks())
    await act(() => result.current.startUpload({ ...PAYLOAD, student_ids: [] }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('List should have at least 1 item')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  it('goes to the error state when rows fail to load', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-2' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, { ok: false, status: 500 })))
    const { result } = renderHook(() => useUploadBlanks())
    await act(() => result.current.startUpload(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: {} } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load results')
  })

  it('surfaces job errors, cancellation and a lost connection', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useUploadBlanks())
    await act(() => result.current.startUpload(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Assignment does not accept file uploads' }))
    expect(result.current.error).toMatch(/file uploads/)

    await act(() => result.current.startUpload(PAYLOAD))
    act(() => FakeEventSource.instances[1].emit('cancelled'))
    expect(result.current.error).toMatch(/cancelled/)

    await act(() => result.current.startUpload(PAYLOAD))
    act(() => FakeEventSource.instances[2].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('abort sends DELETE; reset clears everything', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useUploadBlanks())
    await act(() => result.current.startUpload(PAYLOAD))
    await act(() => result.current.abortUpload())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/upload_blanks/job-4', { method: 'DELETE' })
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
  })
})
