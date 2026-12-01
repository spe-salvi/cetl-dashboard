/**
 * useReport — the stored approved-accommodations report.
 *
 *   GET    /api/accommodations_audit/report  → { report: {...} | null }
 *   POST   /api/accommodations_audit/report  (multipart field: file) → report info
 *   DELETE /api/accommodations_audit/report
 *
 * The report is uploaded once, before auditing; every audit is then
 * compared against it automatically.
 */

import { useState, useEffect, useCallback } from 'react'

const URL = '/api/accommodations_audit/report'

/** Loads the stored report on mount and exposes upload/remove/refresh plus busy and error flags. */
export function useReport() {
  const [report, setReport] = useState(null)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  /** Re-reads the stored report's details from the server. */
  const refresh = useCallback(async () => {
    try {
      const res = await fetch(URL)
      if (!res.ok) throw new Error(`Couldn't load the stored report (${res.status}).`)
      const data = await res.json()
      setReport(data.report || null)
      setError('')
    } catch (err) {
      setError(err.message || "Couldn't load the stored report.")
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => { refresh() }, [refresh])

  /** Uploads a new report, replacing the stored one; shows the server's reason if it's rejected. */
  const upload = useCallback(async (file) => {
    if (!file) return
    setBusy(true)
    setError('')
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await fetch(URL, { method: 'POST', body: formData })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `Upload failed (${res.status}).`)
      }
      setReport(await res.json())
    } catch (err) {
      setError(err.message || 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }, [])

  /** Deletes the stored report. */
  const remove = useCallback(async () => {
    setBusy(true)
    setError('')
    try {
      const res = await fetch(URL, { method: 'DELETE' })
      if (!res.ok) throw new Error(`Delete failed (${res.status}).`)
      setReport(null)
    } catch (err) {
      setError(err.message || 'Delete failed.')
    } finally {
      setBusy(false)
    }
  }, [])

  return { report, loaded, busy, error, upload, remove, refresh }
}
