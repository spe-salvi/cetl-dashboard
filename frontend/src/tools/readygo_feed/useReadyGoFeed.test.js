import { renderHook, act, waitFor } from '@testing-library/react'
import { useReadyGoFeed, JOB_STATE, formatDetail } from './useReadyGoFeed.js'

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

const SEGMENTS = [{ label: 'grad_ol_one', count: 2 }, { label: 'ol_long', count: 5 }]
const STATS = { term_id: 101, semester_type: 'fa-sp', total_courses: 7 }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useReadyGoFeed', () => {
  it('posts the form, follows progress, and loads stats and segments from the result event', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(SEGMENTS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useReadyGoFeed())

    const payload = { term_id: 101 }
    await act(() => result.current.startRun(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/readygo_feed', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/readygo_feed/job-1/stream')

    act(() => es.emit('start', { message: 'Fetching courses...' }))
    expect(result.current.progress.desc).toBe('Fetching courses...')
    act(() => es.emit('progress', { completed: 1, total: 2, pct: 50, desc: 'Fetched 7' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 2, pct: 50, desc: 'Fetched 7' })

    act(() => es.emit('result', { result: { stats: STATS, segments: SEGMENTS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(result.current.stats).toEqual(STATS)
    expect(fetchMock).toHaveBeenLastCalledWith('/api/readygo_feed/job-1/segments')
    expect(result.current.segments).toEqual(SEGMENTS)
    expect(es.closed).toBe(true)
  })

  it('does not read stats from a legacy data.value payload', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(SEGMENTS)))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }))
    act(() => FakeEventSource.instances[0].emit('result', { value: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(result.current.stats).toBeNull()
  })

  it('goes to the error state when the segments fetch fails instead of storing the error body', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Job is not complete')
    expect(result.current.segments).toEqual([])
  })

  it('routes a 422 to the form error as joined text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'Input should be a valid integer' }, { msg: 'Field required' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 'x' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be a valid integer Field required')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('enters the error state when the server refuses to start', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('falls back to a generic message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 500, json: async () => { throw new SyntaxError('bad json') },
    }))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to start run')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({}))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'term_id is required' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('term_id is required')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startRun({ term_id: 1 }))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('aborts with DELETE and builds encoded segment download URLs', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useReadyGoFeed())
    expect(result.current.segmentDownloadUrl('ol_long')).toBeNull()
    await act(() => result.current.startRun({ term_id: 1 }))

    await act(() => result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/readygo_feed/job-5', { method: 'DELETE' })
    expect(result.current.segmentDownloadUrl('a b')).toBe('/api/readygo_feed/job-5/segments/a%20b/download')
    expect(result.current.segmentChangesUrl('a b')).toBe('/api/readygo_feed/job-5/segments/a%20b/changes')
  })

  it('reset closes the stream and returns to idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-6' })))
    const { result } = renderHook(() => useReadyGoFeed())
    await act(() => result.current.startRun({ term_id: 1 }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.jobId).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})

describe('formatDetail', () => {
  it('passes strings through and joins Pydantic error arrays', () => {
    expect(formatDetail('nope')).toBe('nope')
    expect(formatDetail([{ msg: 'a' }, { msg: 'b' }])).toBe('a b')
    expect(formatDetail(undefined)).toBe('')
  })
})
