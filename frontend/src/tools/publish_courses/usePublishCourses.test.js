import { renderHook, act, waitFor } from '@testing-library/react'
import { usePublishCourses, JOB_STATE, formatDetail } from './usePublishCourses.js'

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

const ROWS = [{ course_id: 1, name: 'Ethics', status: 'success' }]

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
    expect(formatDetail([{ msg: 'Value error, A' }, { msg: 'B' }])).toBe('Value error, A B')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('usePublishCourses', () => {
  it('posts the payload, streams events, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => usePublishCourses())

    const payload = { term_id: 1, action: 'publish', dry_run: true }
    await act(() => result.current.startReport(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/publish_courses', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/publish_courses/job-1/stream')

    act(() => es.emit('progress', { completed: 1, total: 2, pct: 50, desc: 'Applying publish (1/2)' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 2, pct: 50, desc: 'Applying publish (1/2)' })

    act(() => es.emit('result', { result: { stats: { dry_run: true, counts: { dry_run: 1 } } } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/publish_courses/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats.dry_run).toBe(true)
    expect(result.current.downloadUrl).toBe('/api/publish_courses/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body'], msg: 'Value error, Provide exactly one of term_id or term_name.' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ action: 'publish' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Value error, Provide exactly one of term_id or term_name.')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ term_id: 1, action: 'publish' }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ term_id: 999, action: 'publish' }))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'No enrollment term found with id 999' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toMatch(/999/)
  })

  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ term_id: 1, action: 'publish' }))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startReport({ term_id: 1, action: 'publish' }))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ term_id: 1, action: 'publish' }))
    await act(() => result.current.abortReport())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/publish_courses/job-4', { method: 'DELETE' })
  })

  it('reset returns to idle and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => usePublishCourses())
    await act(() => result.current.startReport({ term_id: 1, action: 'publish' }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
