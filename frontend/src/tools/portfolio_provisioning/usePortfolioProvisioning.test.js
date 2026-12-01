import { renderHook, act, waitFor } from '@testing-library/react'
import { useSingleHire, useBatch, JOB_STATE, formatDetail } from './usePortfolioProvisioning.js'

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

const FILE = new File(['x'], 'hires.xlsx')
const OPTIONS = { dry_run: true, professor_mode: 'search', department_mode: 'id' }
const STATS = { dry_run: true, total: 2, succeeded: 1, needs_review: 1, failed: 0, skipped: 1 }
const ROWS = [{ professor_query: 'jsmith', department_query: 'History', status: 'success' }]

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useSingleHire', () => {
  it('posts the payload as JSON to /single and stores the response', async () => {
    const body = { status: 'success', course_code: 'P-jsmith' }
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(body))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useSingleHire())

    const payload = { professor: 'jsmith', department: 'History', dry_run: true }
    let returned
    await act(async () => { returned = await result.current.submit(payload) })

    expect(fetchMock).toHaveBeenCalledWith('/api/portfolio_provisioning/single', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(returned).toEqual(body)
    expect(result.current.result).toEqual(body)
    expect(result.current.loading).toBe(false)
  })

  it('shows a Pydantic 422 as joined text rather than an object', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'Field required' }, { msg: 'Input should be a valid boolean' }] },
      { ok: false, status: 422 },
    )))
    const { result } = renderHook(() => useSingleHire())
    await act(() => result.current.submit({}))
    expect(result.current.error).toBe('Field required Input should be a valid boolean')
    expect(result.current.result).toBeNull()
  })

  it('reset clears the result and error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ status: 'failed' })))
    const { result } = renderHook(() => useSingleHire())
    await act(() => result.current.submit({}))
    act(() => result.current.reset())
    expect(result.current.result).toBeNull()
    expect(result.current.error).toBeNull()
  })
})

describe('useBatch', () => {
  it('uploads the file with its options as multipart form data', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-1' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/portfolio_provisioning')
    expect(init.method).toBe('POST')
    expect(init.body.get('file')).toBe(FILE)
    expect(init.body.get('dry_run')).toBe('true')
    expect(init.body.get('professor_mode')).toBe('search')
    expect(init.body.get('department_mode')).toBe('id')
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(FakeEventSource.instances[0].url).toBe('/api/portfolio_provisioning/job-1/stream')
    // Skipped rows come with the result; nothing else is fetched while the job runs.
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('follows progress then loads stats, skipped rows and result rows from the result event', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
    const es = FakeEventSource.instances[0]

    act(() => es.emit('start', { total: 2, skipped: 1 }))
    expect(result.current.progress.total).toBe(2)
    act(() => es.emit('progress', { completed: 1, total: 2, pct: 50, desc: 'jsmith -> History' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 2, pct: 50, desc: 'jsmith -> History' })

    act(() => es.emit('result', { result: { stats: STATS, skipped: ['Row 3: blank Department'] } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.skipped).toEqual(['Row 3: blank Department'])
    expect(result.current.rows).toEqual(ROWS)
    expect(fetchMock).toHaveBeenLastCalledWith('/api/portfolio_provisioning/job-1/rows')
    expect(result.current.downloadUrl).toBe('/api/portfolio_provisioning/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('does not read stats from a legacy data.value payload', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS)))
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
    act(() => FakeEventSource.instances[0].emit('result', { value: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(result.current.stats).toBeNull()
  })

  it('goes to the error state when the rows fetch fails instead of storing the error body', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete (status: running)' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Job is not complete (status: running)')
    expect(result.current.rows).toEqual([])
    expect(result.current.downloadUrl).toBeNull()
  })

  it('routes a 422 to the form error as joined text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'Field required' }] }, { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Field required')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('passes a string 422 detail (e.g. missing columns) straight to the form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'The uploaded sheet is missing required column(s): department.' }, { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS, setFormError))
    expect(setFormError).toHaveBeenCalledWith('The uploaded sheet is missing required column(s): department.')
  })

  it('enters the error state when the server refuses to start', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('shows job errors, cancellation and lost connections as the error state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => useBatch())

    await act(() => result.current.startRun(FILE, OPTIONS))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'boom' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('boom')

    await act(() => result.current.startRun(FILE, OPTIONS))
    act(() => FakeEventSource.instances[1].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startRun(FILE, OPTIONS))
    act(() => FakeEventSource.instances[2].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('aborts the running job with DELETE', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
    await act(() => result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/portfolio_provisioning/job-3', { method: 'DELETE' })
  })

  it('reset closes the stream and returns to idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => useBatch())
    await act(() => result.current.startRun(FILE, OPTIONS))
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
