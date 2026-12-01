import { renderHook, act, waitFor } from '@testing-library/react'
import { useDeleteInactive, JOB_STATE, formatErrorDetail } from './useDeleteInactive.js'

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

const ROWS = [{ enrollment_id: 1, sis_user_id: 'S1', status: 'targeted' }]
const STATS = { dry_run: true, rollback_available: true, enrollments_targeted: 1 }

/** Starts a run whose POST returns job-1 and returns the hook result, fetch mock, and stream. */
async function startedRun(payload = { term_key: 'orgs', dry_run: true, concurrency: 20 }) {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
    .mockResolvedValueOnce(jsonResponse(ROWS))
  vi.stubGlobal('fetch', fetchMock)
  const hook = renderHook(() => useDeleteInactive())
  await act(() => hook.result.current.startRun(payload))
  return { result: hook.result, fetchMock, es: FakeEventSource.instances[0] }
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('formatErrorDetail', () => {
  it('passes strings through, joins pydantic error lists, and blanks empty input', () => {
    expect(formatErrorDetail('Unknown term key')).toBe('Unknown term key')
    expect(formatErrorDetail([{ loc: ['body', 'concurrency'], msg: 'too big' }, { msg: 'bad' }])).toBe('too big; bad')
    expect(formatErrorDetail(undefined)).toBe('')
  })
})

describe('useDeleteInactive', () => {
  it('posts the payload to the tool endpoint and opens the job stream', async () => {
    const payload = { term_key: 'orgs', dry_run: false, concurrency: 5 }
    const { result, fetchMock, es } = await startedRun(payload)
    expect(fetchMock).toHaveBeenCalledWith('/api/delete_inactive', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(es.url).toBe('/api/delete_inactive/job-1/stream')
  })

  it('tracks progress and warning events', async () => {
    const { result, es } = await startedRun()
    act(() => es.emit('progress', { phase: 'scan', completed: 2, total: 4, pct: 50, desc: 'Scanning (2/4)' }))
    expect(result.current.progress).toEqual({ completed: 2, total: 4, pct: 50, desc: 'Scanning (2/4)' })
    act(() => es.emit('warning', { message: 'Config is stale' }))
    act(() => es.emit('warning', { message: 'No courses' }))
    expect(result.current.warnings).toEqual(['Config is stale', 'No courses'])
  })

  it('reads stats from the result event (data.result), loads rows, and exposes download URLs', async () => {
    const { result, fetchMock, es } = await startedRun()
    act(() => es.emit('result', { result: { stats: STATS, rows: ROWS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/delete_inactive/job-1/rows')
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.rollbackUrl).toBe('/api/delete_inactive/job-1/rollback')
    expect(result.current.downloadUrl).toBe('/api/delete_inactive/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('offers no rollback URL when the run targeted nothing', async () => {
    const { result, es } = await startedRun()
    act(() => es.emit('result', { result: { stats: { ...STATS, rollback_available: false } } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(result.current.rollbackUrl).toBeNull()
  })

  it('ends in ERROR if the rows request fails', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useDeleteInactive())
    await act(() => result.current.startRun({ term_key: 'orgs' }))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toMatch(/409/)
  })

  it('sends a 422 string detail back to the form and returns to idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse({ detail: "Unknown term key 'x'." }, { ok: false, status: 422 }),
    ))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useDeleteInactive())
    await act(() => result.current.startRun({ term_key: 'x' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith("Unknown term key 'x'.")
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('turns a 422 pydantic error list into a readable string for the form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'concurrency'], msg: 'Input should be less than or equal to 50' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useDeleteInactive())
    await act(() => result.current.startRun({ term_key: 'orgs', concurrency: 99 }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be less than or equal to 50')
  })

  it('goes to ERROR when the POST fails for another reason', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      jsonResponse({ detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 }),
    ))
    const { result } = renderHook(() => useDeleteInactive())
    await act(() => result.current.startRun({ term_key: 'orgs' }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('shows the job error message on an error event', async () => {
    const { result, es } = await startedRun()
    act(() => es.emit('error', { error: 'Canvas 500' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Canvas 500')
    expect(es.closed).toBe(true)
  })

  it('reports a cancelled run as an error', async () => {
    const { result, es } = await startedRun()
    act(() => es.emit('cancelled'))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Run cancelled.')
  })

  it('treats a dropped stream as an error', async () => {
    const { result, es } = await startedRun()
    act(() => es.onerror())
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('abortRun sends DELETE for the current job', async () => {
    const { result, fetchMock } = await startedRun()
    fetchMock.mockResolvedValueOnce(jsonResponse({}))
    await act(() => result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/delete_inactive/job-1', { method: 'DELETE' })
  })

  it('reset returns everything to idle and closes the stream', async () => {
    const { result, es } = await startedRun()
    act(() => es.emit('warning', { message: 'w' }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.jobId).toBeNull()
    expect(result.current.warnings).toEqual([])
    expect(es.closed).toBe(true)
  })
})
