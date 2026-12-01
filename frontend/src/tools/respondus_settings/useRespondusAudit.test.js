import { renderHook, act, waitFor } from '@testing-library/react'
import { useRespondusAudit, JOB_STATE, formatDetail } from './useRespondusAudit.js'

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

const PAYLOAD = { term_ids: [117], concurrency: 20 }
const STATS = { total_courses: 2, courses_with_errors: 1, api_errors: 0 }
const ROWS = [
  {
    sis_course_id: 'THE-101', course_name: 'Theology', any_present: true, tab_enabled: true,
    has_page: true, has_file: false, has_link: false, has_classic_quiz: true, has_new_quiz: false,
  },
]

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
    expect(formatDetail([{ msg: 'List should have at least 1 item' }, { msg: 'B' }]))
      .toBe('List should have at least 1 item B')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useRespondusAudit', () => {
  it('posts the payload, streams progress, and loads rows and stats from data.result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useRespondusAudit())

    await act(() => result.current.startAudit(PAYLOAD))

    expect(fetchMock).toHaveBeenCalledWith('/api/respondus_settings', expect.objectContaining({
      method: 'POST', body: JSON.stringify(PAYLOAD),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/respondus_settings/job-1/stream')

    act(() => es.emit('start', { message: 'Fetching courses...' }))
    expect(result.current.progress.desc).toBe('Fetching courses...')
    act(() => es.emit('progress', { completed: 1, total: 2, pct: 50, desc: 'Auditing courses' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 2, pct: 50, desc: 'Auditing courses' })

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/respondus_settings/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.progress.pct).toBe(100)
    expect(result.current.downloadUrl).toBe('/api/respondus_settings/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('goes to the error state when the rows request fails instead of using the error body as rows', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-2' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load results')
    expect(result.current.rows).toEqual([])
  })

  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'term_ids'], msg: 'List should have at least 1 item after validation, not 0' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit({ term_ids: [] }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('List should have at least 1 item after validation, not 0')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('falls back to a generic message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 500, json: async () => { throw new Error('not json') },
    }))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    expect(result.current.error).toBe('Failed to start audit')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Canvas API error 403' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Canvas API error 403')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled audit and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Audit cancelled.')

    await act(() => result.current.startAudit(PAYLOAD))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('ignores warning events without leaving the running state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'Could not audit course THE-101 (1): Forbidden' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.error).toBeNull()
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-6' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    await act(() => result.current.abortAudit())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/respondus_settings/job-6', { method: 'DELETE' })
  })

  it('reset returns to idle, closes the stream and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-7' })))
    const { result } = renderHook(() => useRespondusAudit())
    await act(() => result.current.startAudit(PAYLOAD))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
