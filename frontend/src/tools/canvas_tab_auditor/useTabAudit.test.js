import { renderHook, act, waitFor } from '@testing-library/react'
import { useTabAudit, JOB_STATE, formatDetail } from './useTabAudit.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Records the stream URL and registers this instance so tests can find it. */
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  /** Marks the stream closed, like the real close(). */
  close() { this.closed = true }
  /** Delivers one fake server event to the hook. */
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** Builds a minimal fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const ROWS = [
  { course_id: 1, sis_id: 'S1', course_code: 'A1', course_name: 'Alpha', status: 'Yes', error: null },
]
const STATS = {
  tool_name: 'Zoom', total_courses: 1, courses_enabled: 1,
  courses_disabled: 0, errors: 0, success_rate: 100,
}
const FORM = { tool_name: 'Zoom', term_ids: [117], concurrency: 20 }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('formatDetail', () => {
  it('passes strings through and joins pydantic error lists', () => {
    expect(formatDetail('nope')).toBe('nope')
    expect(formatDetail([{ msg: 'Field required' }, { msg: 'Too short' }])).toBe('Field required Too short')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useTabAudit', () => {
  it('starts idle with no download link', () => {
    const { result } = renderHook(() => useTabAudit())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
  })

  it('posts the form, streams progress, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTabAudit())

    await act(() => result.current.startAudit(FORM))

    expect(fetchMock).toHaveBeenCalledWith('/api/canvas_tab_auditor', expect.objectContaining({
      method: 'POST', body: JSON.stringify(FORM),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/canvas_tab_auditor/job-1/stream')

    act(() => es.emit('start', { message: 'Fetching courses...' }))
    expect(result.current.progress.desc).toBe('Fetching courses...')

    act(() => es.emit('progress', { completed: 5, total: 10, pct: 50, desc: 'Auditing for "Zoom"' }))
    expect(result.current.progress).toEqual({ completed: 5, total: 10, pct: 50, desc: 'Auditing for "Zoom"' })

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/canvas_tab_auditor/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.progress.pct).toBe(100)
    expect(result.current.downloadUrl).toBe('/api/canvas_tab_auditor/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('goes to the error state when the rows request fails', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-r' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))

    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load results')
    expect(result.current.rows).toEqual([])
  })

  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'term_ids'], msg: 'List should have at least 1 item' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit({ tool_name: 'Zoom', term_ids: [] }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('List should have at least 1 item')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('falls back to a generic message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 500, json: async () => { throw new SyntaxError('bad json') },
    }))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))
    expect(result.current.error).toBe('Failed to start audit')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Canvas API error 401' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Canvas API error 401')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled audit and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Audit cancelled.')

    await act(() => result.current.startAudit(FORM))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))
    await act(() => result.current.abortAudit())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/canvas_tab_auditor/job-4', { method: 'DELETE' })
  })

  it('abort does nothing before a job has started', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.abortAudit())
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('reset returns to idle, closes the stream, and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useTabAudit())
    await act(() => result.current.startAudit(FORM))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
