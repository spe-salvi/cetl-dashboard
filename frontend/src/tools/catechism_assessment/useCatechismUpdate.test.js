import { renderHook, act, waitFor } from '@testing-library/react'
import { useCatechismUpdate, UPDATE_STATE } from './useCatechismUpdate.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  close() { this.closed = true }
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** A fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const PLAN = { term: { id: 121 }, courses: ['101'], blueprints: [], sections: [], stats: { sections: 0 } }
const OUTCOME = { term: { id: 121 }, blueprints: [], sections: [], stats: { steps: 0 } }
const FORM = { term_id: 121, dates: {}, courses: ['101'] }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Runs Prepare to the PLANNED state; returns the fetch mock and hook result. */
async function planned(fetchMock) {
  vi.stubGlobal('fetch', fetchMock)
  const { result } = renderHook(() => useCatechismUpdate())
  await act(() => result.current.prepare(FORM))
  act(() => FakeEventSource.instances[0].emit('result', { result: {} }))
  await waitFor(() => expect(result.current.state).toBe(UPDATE_STATE.PLANNED))
  return result
}

describe('useCatechismUpdate', () => {
  it('prepares a plan, then applies it with the choices', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(PLAN))
      .mockResolvedValueOnce(jsonResponse({ job_id: 'apply-1' }))
      .mockResolvedValueOnce(jsonResponse(OUTCOME))
    const result = await planned(fetchMock)
    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/catechism_assessment/plan', expect.objectContaining({
      method: 'POST', body: JSON.stringify(FORM),
    }))
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/catechism_assessment/plan-1/plan')
    expect(result.current.plan).toEqual(PLAN)

    await act(() => result.current.apply({ 21: 10 }))
    expect(result.current.state).toBe(UPDATE_STATE.APPLYING)
    expect(fetchMock).toHaveBeenNthCalledWith(3, '/api/catechism_assessment/apply', expect.objectContaining({
      body: JSON.stringify({ plan_job_id: 'plan-1', choices: { 21: 10 } }),
    }))
    const es = FakeEventSource.instances[1]
    expect(es.url).toBe('/api/catechism_assessment/apply-1/stream')
    act(() => es.emit('progress', { completed: 2, total: 8, pct: 25, desc: 'Syncing blueprints' }))
    expect(result.current.progress.desc).toBe('Syncing blueprints')
    act(() => es.emit('result', { result: {} }))
    await waitFor(() => expect(result.current.state).toBe(UPDATE_STATE.APPLIED))
    expect(fetchMock).toHaveBeenNthCalledWith(4, '/api/catechism_assessment/apply-1/outcome')
    expect(result.current.outcome).toEqual(OUTCOME)
  })

  it('sends a 422 from Prepare back to the form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(
      jsonResponse({ detail: [{ msg: 'courses: too short' }] }, { ok: false, status: 422 })))
    const { result } = renderHook(() => useCatechismUpdate())
    const setFormError = vi.fn()
    await act(() => result.current.prepare(FORM, setFormError))
    expect(setFormError).toHaveBeenCalledWith('courses: too short')
    expect(result.current.state).toBe(UPDATE_STATE.IDLE)
  })

  it('shows a refused Apply (e.g. a stale plan) as the error', async () => {
    const result = await planned(vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(PLAN))
      .mockResolvedValueOnce(jsonResponse({ detail: 'This plan is over an hour old. Prepare the update again.' },
        { ok: false, status: 409 })))
    await act(() => result.current.apply({}))
    expect(result.current.state).toBe(UPDATE_STATE.ERROR)
    expect(result.current.error).toMatch(/over an hour old/)
  })

  it('cancels only a running Prepare', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' })).mockResolvedValue({ ok: true })
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useCatechismUpdate())
    await act(() => result.current.prepare(FORM))
    await act(() => result.current.abort())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/catechism_assessment/plan-1', { method: 'DELETE' })
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.state).toBe(UPDATE_STATE.ERROR)
    expect(result.current.error).toBe('Prepare cancelled.')
  })

  it('resets to idle', async () => {
    const result = await planned(vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(PLAN)))
    act(() => result.current.reset())
    expect(result.current.state).toBe(UPDATE_STATE.IDLE)
    expect(result.current.plan).toBeNull()
  })
})
