import { renderHook, act, waitFor } from '@testing-library/react'
import { useAudit, JOB_STATE } from './useAudit.js'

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

const ROWS = [{ user_id: 1, has_accommodation: true, accommodation_type: 'extra_time' }]

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useAudit', () => {
  it('posts the scope, follows progress, and loads rows when the job finishes', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useAudit())

    const payload = { course: '12977', engine: 'all', types: ['extra_time'] }
    await act(() => result.current.startAudit(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/accommodations_audit', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/accommodations_audit/job-1/stream')

    act(() => es.emit('start', { total: 4 }))
    expect(result.current.progress.total).toBe(4)
    act(() => es.emit('progress', { completed: 2, total: 4, pct: 50, desc: 'Auditing (new)' }))
    expect(result.current.progress).toEqual({ completed: 2, total: 4, pct: 50, desc: 'Auditing (new)' })
    act(() => es.emit('enrich', { message: 'Enriching display data...' }))
    expect(result.current.phase).toBe('enriching')

    act(() => es.emit('result', { result: { metrics: { counters: { row_count: 1 } }, warnings: ['w1'] } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/accommodations_audit/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.warnings).toEqual(['w1'])
    expect(result.current.comparison).toBeNull()
    expect(result.current.downloadUrl).toBe('/api/accommodations_audit/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('also fetches the stored-report comparison when the result says there is one', async () => {
    const comparison = { findings: [], summary: { ok: 1 } }
    const fetchMock = vi.fn((url) => {
      if (url === '/api/accommodations_audit') return Promise.resolve(jsonResponse({ job_id: 'job-2' }))
      if (url.endsWith('/rows')) return Promise.resolve(jsonResponse(ROWS))
      if (url.endsWith('/reconciliation')) return Promise.resolve(jsonResponse(comparison))
      return Promise.reject(new Error(`unexpected ${url}`))
    })
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ term: '117' }))

    act(() => FakeEventSource.instances[0].emit('result', { result: { reconciliation: { findings: [] } } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenCalledWith('/api/accommodations_audit/job-2/reconciliation')
    expect(result.current.comparison).toEqual(comparison)
  })

  it('routes a 422 to the form error and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'Quiz requires a course.' }, { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ quiz: '1' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Quiz requires a course.')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('enters the error state when the server refuses to start (e.g. missing config)', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ course: '1' }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ term: '1', report_scoped: true }))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'no report is stored' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('no report is stored')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ course: '1' }))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Audit cancelled.')

    await act(() => result.current.startAudit({ course: '1' }))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ course: '1' }))
    await act(() => result.current.abortAudit())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/accommodations_audit/job-5', { method: 'DELETE' })
  })

  it('reset returns to idle, closes the stream, and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-6' })))
    const { result } = renderHook(() => useAudit())
    await act(() => result.current.startAudit({ course: '1' }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('starts the extensions report at /extensions and reads it back the same way', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-x' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useAudit('/extensions'))

    await act(() => result.current.startAudit({ term: '117', engine: 'all' }))
    expect(fetchMock).toHaveBeenCalledWith('/api/accommodations_audit/extensions', expect.objectContaining({ method: 'POST' }))
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/accommodations_audit/job-x/stream')

    act(() => es.emit('result', { result: { reconciliation: null } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(result.current.downloadUrl).toBe('/api/accommodations_audit/job-x/download')
  })
})
