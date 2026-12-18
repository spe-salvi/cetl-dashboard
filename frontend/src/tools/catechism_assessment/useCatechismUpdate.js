/**
 * useCatechismUpdate — Prepare and Apply for the Catechism Assessment update.
 *
 * Backend contract (see tools/catechism_assessment/routes.py):
 *   POST /api/catechism_assessment/plan          → { job_id }  (body: { term_id, dates, courses })
 *   GET  /api/catechism_assessment/{id}/plan     → { term, dates, courses, blueprints, sections, stats }
 *   POST /api/catechism_assessment/apply         → { job_id }  (body: { plan_job_id, choices })
 *   GET  /api/catechism_assessment/{id}/outcome  → { term, blueprints, sections, stats }
 *   GET  /api/catechism_assessment/{id}/stream   → SSE events (both jobs)
 *   DELETE /api/catechism_assessment/{id}        → cancel Prepare
 */

import { useState, useRef, useCallback } from 'react'
import { formatDetail } from './useCatechismReview.js'

const API_BASE = '/api/catechism_assessment'

export const UPDATE_STATE = {
  IDLE:      'idle',
  PREPARING: 'preparing',
  PLANNED:   'planned',
  APPLYING:  'applying',
  APPLIED:   'applied',
  ERROR:     'error',
}

const EMPTY_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }

/** POSTs JSON and returns the parsed body; throws with the server's detail (and status) on failure. */
async function postJson(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const payload = await res.json().catch(() => ({}))
    const err = new Error(formatDetail(payload.detail) || `Request failed (${res.status})`)
    err.status = res.status
    throw err
  }
  return res.json()
}

/**
 * Hook behind the Update tab: Prepare reads the term and returns a plan;
 * the person may change sections' blueprints; Apply carries it out.
 */
export function useCatechismUpdate() {
  const [state, setState] = useState(UPDATE_STATE.IDLE)
  const [planJobId, setPlanJobId] = useState(null)
  const [progress, setProgress] = useState(EMPTY_PROGRESS)
  const [plan, setPlan] = useState(null)
  const [outcome, setOutcome] = useState(null)
  const [warnings, setWarnings] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream. */
  const closeStream = () => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
  }

  /** Back to an empty Update tab. */
  const reset = useCallback(() => {
    closeStream()
    setState(UPDATE_STATE.IDLE)
    setPlanJobId(null)
    setProgress(EMPTY_PROGRESS)
    setPlan(null)
    setOutcome(null)
    setWarnings([])
    setError(null)
  }, [])

  /** Stops listening and shows `message` as the failure. */
  const fail = useCallback((message) => {
    closeStream()
    setError(message)
    setState(UPDATE_STATE.ERROR)
  }, [])

  /**
   * Follows a job's events; on its result, GETs `${id}/${resource}` and
   * hands the body to `onLoaded`.
   */
  const follow = useCallback((jobId, resource, onLoaded, cancelledMessage) => {
    const es = new EventSource(`${API_BASE}/${jobId}/stream`)
    esRef.current = es
    /** Handles one SSE event from the job registry. */
    es.onmessage = (e) => {
      const event = JSON.parse(e.data)
      const data = event.data || {}
      if (event.type === 'start') {
        setProgress({ ...EMPTY_PROGRESS, desc: data.message || 'Starting…' })
      } else if (event.type === 'progress') {
        setProgress({
          completed: data.completed ?? 0, total: data.total ?? 0,
          pct: data.pct ?? 0, desc: data.desc || '',
        })
      } else if (event.type === 'warning') {
        if (data.message) setWarnings(w => [...w, data.message])
      } else if (event.type === 'result') {
        closeStream()
        setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
        fetch(`${API_BASE}/${jobId}/${resource}`)
          .then(r => {
            if (!r.ok) throw new Error('Could not load the results')
            return r.json()
          })
          .then(onLoaded)
          .catch(err => fail(err.message))
      } else if (event.type === 'error') {
        fail(data.error || 'An unexpected error occurred.')
      } else if (event.type === 'cancelled') {
        fail(cancelledMessage)
      }
    }
    /** Treats a dropped stream as a failure. */
    es.onerror = () => {
      if (esRef.current) fail('Connection to server lost.')
    }
  }, [fail])

  /** Starts Prepare with `{ term_id, dates, courses }`; a 422 goes back to the form. */
  const prepare = useCallback(async (formData, setFormError) => {
    reset()
    setState(UPDATE_STATE.PREPARING)
    try {
      const { job_id } = await postJson(`${API_BASE}/plan`, formData)
      setPlanJobId(job_id)
      follow(job_id, 'plan', body => {
        setPlan(body)
        setState(UPDATE_STATE.PLANNED)
      }, 'Prepare cancelled.')
    } catch (err) {
      if (err.status === 422 && setFormError) {
        setFormError(err.message)
        setState(UPDATE_STATE.IDLE)
        return
      }
      fail(err.message)
    }
  }, [reset, follow, fail])

  /** Applies the prepared plan; `choices` maps section id → blueprint id or null (only changed ones needed). */
  const apply = useCallback(async (choices) => {
    if (!planJobId) return
    setWarnings([])
    setProgress(EMPTY_PROGRESS)
    setState(UPDATE_STATE.APPLYING)
    try {
      const { job_id } = await postJson(`${API_BASE}/apply`, { plan_job_id: planJobId, choices })
      follow(job_id, 'outcome', body => {
        setOutcome(body)
        setState(UPDATE_STATE.APPLIED)
      }, 'Apply was stopped partway: run a review to see what changed.')
    } catch (err) {
      fail(err.message)
    }
  }, [planJobId, follow, fail])

  /** Cancels a running Prepare (Apply isn't stopped halfway). */
  const abort = useCallback(async () => {
    if (!planJobId || state !== UPDATE_STATE.PREPARING) return
    try {
      await fetch(`${API_BASE}/${planJobId}`, { method: 'DELETE' })
    } catch {
      // ignore: the stream reports the cancellation
    }
  }, [planJobId, state])

  return { state, progress, plan, outcome, warnings, error, prepare, apply, abort, reset }
}
