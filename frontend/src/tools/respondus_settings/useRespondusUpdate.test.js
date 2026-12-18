import { renderHook, act, waitFor } from '@testing-library/react'
import { useRespondusUpdate, UPDATE_STATE } from './useRespondusUpdate.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Registers this instance so the test can find it. */
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  /** Marks the stream closed. */
  close() { this.closed = true }
  /** Delivers one fake server event to the hook. */
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** A fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const PLAN = { source: { course_id: 1411 }, courses: [], stats: { with_exams: 0 } }
const OUTCOME = { source: { course_id: 1411 }, courses: [], stats: { steps: 0 } }
const FORM = { term_ids: [121], delivery: 'online' }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Runs Prepare to the PLANNED state; returns the hook result. */
async function planned(fetchMock) {
  vi.stubGlobal('fetch', fetchMock)
  const { result } = renderHook(() => useRespondusUpdate())
  await act(() => result.current.prepare(FORM))
  act(() => FakeEventSource.instances[0].emit('result', { result: {} }))
  await waitFor(() => expect(result.current.state).toBe(UPDATE_STATE.PLANNED))
  return result
}

describe('useRespondusUpdate', () => {
  it('prepares a plan, then applies it with the courses left out', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(PLAN))
      .mockResolvedValueOnce(jsonResponse({ job_id: 'apply-1' }))
      .mockResolvedValueOnce(jsonResponse(OUTCOME))
    const result = await planned(fetchMock)
    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/respondus_settings/plan', expect.objectContaining({
      method: 'POST', body: JSON.stringify(FORM),
    }))
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/respondus_settings/plan-1/plan')
    expect(result.current.plan).toEqual(PLAN)

    await act(() => result.current.apply([51]))
    expect(result.current.state).toBe(UPDATE_STATE.APPLYING)
    expect(fetchMock).toHaveBeenNthCalledWith(3, '/api/respondus_settings/apply', expect.objectContaining({
      body: JSON.stringify({ plan_job_id: 'plan-1', skip: [51] }),
    }))
    const es = FakeEventSource.instances[1]
    expect(es.url).toBe('/api/respondus_settings/apply-1/stream')
    act(() => es.emit('progress', { completed: 2, total: 8, pct: 25, desc: 'Updating courses' }))
    expect(result.current.progress.desc).toBe('Updating courses')
    act(() => es.emit('result', { result: {} }))
    await waitFor(() => expect(result.current.state).toBe(UPDATE_STATE.APPLIED))
    expect(fetchMock).toHaveBeenNthCalledWith(4, '/api/respondus_settings/apply-1/outcome')
    expect(result.current.outcome).toEqual(OUTCOME)
  })

  it('sends a 422 from Prepare back to the form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'List should have at least 1 item' }] }, { ok: false, status: 422 })))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useRespondusUpdate())
    await act(() => result.current.prepare(FORM, setFormError))
    expect(setFormError).toHaveBeenCalledWith('List should have at least 1 item')
    expect(result.current.state).toBe(UPDATE_STATE.IDLE)
  })

  it('shows a refused Apply (an old plan) as the error', async () => {
    const result = await planned(vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(PLAN))
      .mockResolvedValueOnce(jsonResponse(
        { detail: 'This plan is over an hour old. Prepare the update again.' }, { ok: false, status: 409 })))
    await act(() => result.current.apply([]))
    expect(result.current.state).toBe(UPDATE_STATE.ERROR)
    expect(result.current.error).toBe('This plan is over an hour old. Prepare the update again.')
  })

  it('reports a failed Prepare job (an unusable source course)', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'plan-1' })))
    const { result } = renderHook(() => useRespondusUpdate())
    await act(() => result.current.prepare(FORM))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Could not read the source course (1411): 403' }))
    expect(result.current.state).toBe(UPDATE_STATE.ERROR)
    expect(result.current.error).toBe('Could not read the source course (1411): 403')
  })

  it('cancels only a running Prepare', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'plan-1' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useRespondusUpdate())
    await act(() => result.current.prepare(FORM))
    await act(() => result.current.abort())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/respondus_settings/plan-1', { method: 'DELETE' })
  })
})
