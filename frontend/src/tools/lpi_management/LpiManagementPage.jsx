/**
 * LPI Management page: manage the stored input files (Section Master, Nat Sci
 * Core list, historical evaluation CSVs) and run the Request List build, which
 * downloads a zip of IASystems upload CSVs.
 */
import { useEffect, useRef, useState } from 'react'
import styles from './LpiManagementPage.module.css'

const FILES_URL = '/api/lpi_management/files'
const RUN_URL = '/api/lpi_management/run'

/** Human-readable file size, e.g. 2048 -> "2.0 KB". */
function formatBytes(n) {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

/** Show an ISO timestamp in the viewer's local date/time format. */
function formatWhen(iso) {
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

/** A labelled "Choose file" button for the Run card's per-run override files. */
function FilePicker({ label, hint, multiple, files, onChange, required }) {
  const inputRef = useRef(null)

  /** Pass the picked file (or list of files) up to the page. */
  function handleChange(e) {
    onChange(multiple ? Array.from(e.target.files) : e.target.files[0] || null)
  }

  const display = multiple
    ? (files && files.length > 0 ? `${files.length} file(s) selected` : 'No files selected')
    : (files ? files.name : 'No file selected')

  return (
    <div className={styles.field}>
      <label className={styles.fieldLabel}>
        {label}{required && <span className={styles.required}> *</span>}
      </label>
      {hint && <p className={styles.fieldHint}>{hint}</p>}
      <div className={styles.filePickerRow}>
        <button type="button" className={styles.chooseButton} onClick={() => inputRef.current?.click()}>
          Choose file{multiple ? 's' : ''}
        </button>
        <span className={styles.fileName}>{display}</span>
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".xlsx,.xls,.csv"
        multiple={multiple}
        aria-label={label}
        className={styles.hiddenInput}
        onChange={handleChange}
      />
    </div>
  )
}

/** One row of the Stored Files panel: a single persisted file (Nat Sci Core / Section Master). */
function StoredFileRow({ label, hint, stored, onUpload, onDelete, busy }) {
  const inputRef = useRef(null)

  /** Upload the picked file straight away, then reset the input so the same file can be picked again. */
  function handlePick(e) {
    const file = e.target.files[0]
    e.target.value = ''
    if (file) onUpload(file)
  }

  return (
    <div className={styles.storedRow}>
      <div className={styles.storedInfo}>
        <span className={styles.storedLabel}>{label}</span>
        {hint && <p className={styles.fieldHint}>{hint}</p>}
        {stored ? (
          <span className={styles.storedMeta}>
            Saved {formatWhen(stored.uploaded_at)} · {formatBytes(stored.size_bytes)}
          </span>
        ) : (
          <span className={styles.storedMetaEmpty}>Nothing stored yet</span>
        )}
      </div>
      <div className={styles.storedActions}>
        <button
          type="button"
          className={styles.chooseButton}
          disabled={busy}
          onClick={() => inputRef.current?.click()}
        >
          {stored ? 'Replace' : 'Upload'}
        </button>
        {stored && (
          <button type="button" className={styles.deleteButton} disabled={busy} onClick={onDelete}>
            Delete
          </button>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".xlsx,.xls,.csv"
        aria-label={`Stored ${label}`}
        className={styles.hiddenInput}
        onChange={handlePick}
      />
    </div>
  )
}

/** The whole LPI Management page: Stored files card on top, Run card below. */
export default function LpiManagementPage() {
  const [stored, setStored] = useState(null) // { nat_sci_core, section_master, history: [] }
  const [storedError, setStoredError] = useState('')
  const [busyKey, setBusyKey] = useState('') // which stored-file op is in flight

  const [sectionMaster, setSectionMaster] = useState(null)
  const [natSciCore, setNatSciCore] = useState(null)
  const [historyFiles, setHistoryFiles] = useState([])
  const [status, setStatus] = useState('idle') // idle | running | done | error
  const [error, setError] = useState('')
  const [summary, setSummary] = useState(null)

  /** Reload the Stored files panel from GET /files. */
  async function refreshStored() {
    try {
      const response = await fetch(FILES_URL)
      if (!response.ok) throw new Error(`Couldn't load stored files (${response.status}).`)
      setStored(await response.json())
      setStoredError('')
    } catch (err) {
      setStoredError(err.message || "Couldn't load stored files.")
    }
  }

  useEffect(() => { refreshStored() }, [])

  /** Save a Section Master or Nat Sci Core file for future runs (kind is the URL segment). */
  async function uploadSingle(kind, file) {
    setBusyKey(kind)
    setStoredError('')
    try {
      const formData = new FormData()
      formData.append('file', file)
      const response = await fetch(`${FILES_URL}/${kind}`, { method: 'POST', body: formData })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(body.detail || `Upload failed (${response.status}).`)
      }
      await refreshStored()
    } catch (err) {
      setStoredError(err.message || 'Upload failed.')
    } finally {
      setBusyKey('')
    }
  }

  /** Remove the stored Section Master or Nat Sci Core file. */
  async function deleteSingle(kind) {
    setBusyKey(kind)
    setStoredError('')
    try {
      const response = await fetch(`${FILES_URL}/${kind}`, { method: 'DELETE' })
      if (!response.ok) throw new Error(`Delete failed (${response.status}).`)
      await refreshStored()
    } catch (err) {
      setStoredError(err.message || 'Delete failed.')
    } finally {
      setBusyKey('')
    }
  }

  /** Save one or more historical evaluation CSVs for future runs. */
  async function uploadHistory(files) {
    if (!files || files.length === 0) return
    setBusyKey('history')
    setStoredError('')
    try {
      const formData = new FormData()
      for (const f of files) formData.append('files', f)
      const response = await fetch(`${FILES_URL}/history`, { method: 'POST', body: formData })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(body.detail || `Upload failed (${response.status}).`)
      }
      await refreshStored()
    } catch (err) {
      setStoredError(err.message || 'Upload failed.')
    } finally {
      setBusyKey('')
    }
  }

  /** Remove one stored history CSV by filename. */
  async function deleteHistory(filename) {
    setBusyKey(`history:${filename}`)
    setStoredError('')
    try {
      const response = await fetch(`${FILES_URL}/history/${encodeURIComponent(filename)}`, { method: 'DELETE' })
      if (!response.ok) throw new Error(`Delete failed (${response.status}).`)
      await refreshStored()
    } catch (err) {
      setStoredError(err.message || 'Delete failed.')
    } finally {
      setBusyKey('')
    }
  }

  const hasSectionMaster = Boolean(sectionMaster || stored?.section_master)
  const hasNatSciCore = Boolean(natSciCore || stored?.nat_sci_core)
  const canRun = hasSectionMaster && hasNatSciCore && status !== 'running'

  /** POST the run (with any override files), show the summary header, and save the returned zip. */
  async function handleRun() {
    if (!hasSectionMaster || !hasNatSciCore) {
      setError('Section Master and Nat Sci Core are both required — upload now or save them under Stored Files.')
      return
    }
    setStatus('running')
    setError('')
    setSummary(null)

    const formData = new FormData()
    if (sectionMaster) formData.append('section_master', sectionMaster)
    if (natSciCore) formData.append('nat_sci_core', natSciCore)
    for (const f of historyFiles) formData.append('history_files', f)

    try {
      const response = await fetch(RUN_URL, { method: 'POST', body: formData })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(body.detail || `Run failed (${response.status}).`)
      }

      const summaryHeader = response.headers.get('X-Lpi-Summary')
      if (summaryHeader) setSummary(JSON.parse(summaryHeader))

      const blob = await response.blob()
      const disposition = response.headers.get('Content-Disposition') || ''
      let filename = 'lpi_management_request_lists.zip'
      const match = disposition.match(/filename="?([^"]+)"?/)
      if (match) filename = match[1]

      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      window.URL.revokeObjectURL(url)

      setStatus('done')
    } catch (err) {
      setError(err.message || 'An error occurred during the run.')
      setStatus('error')
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.pageHeader}>
        <h1 className={styles.pageTitle}>LPI Management</h1>
        <p className={styles.pageDesc}>
          Builds the IASystems course-evaluation Request List from a raw Section Master
          export, the Natural Science Core course list, and any historical evaluation-form
          CSVs — assigns each section's Form, computes its evaluation window dates, and
          returns a zip with the Gaming/Online/On-Ground CSVs plus a multi-instructor
          manual-review file (if any sections need one).
        </p>
      </div>

      <div className={styles.card}>
        <h2 className={styles.cardTitle}>Stored files</h2>
        <p className={styles.fieldHint}>
          Save these once and every run reuses them automatically — attach a file below
          only when you want to override what's stored for a single run.
        </p>

        {storedError && <p className={styles.error}>{storedError}</p>}

        <StoredFileRow
          label="Section Master"
          hint="The raw Section Master Excel export for the term."
          stored={stored?.section_master}
          busy={busyKey === 'section_master'}
          onUpload={(f) => uploadSingle('section_master', f)}
          onDelete={() => deleteSingle('section_master')}
        />
        <StoredFileRow
          label="Nat Sci Core list"
          hint="The Online Natural Science Core course-code Excel list."
          stored={stored?.nat_sci_core}
          busy={busyKey === 'nat_sci_core'}
          onUpload={(f) => uploadSingle('nat_sci_core', f)}
          onDelete={() => deleteSingle('nat_sci_core')}
        />

        <div className={styles.field}>
          <label className={styles.fieldLabel}>Historical evaluation CSVs</label>
          <p className={styles.fieldHint}>
            One per past term (e.g. evaluation_list_Fa25.csv). Uploading a file with the
            same name replaces that term's history.
          </p>
          {stored?.history?.length > 0 ? (
            <ul className={styles.historyList}>
              {stored.history.map((f) => (
                <li key={f.name} className={styles.historyItem}>
                  <span className={styles.storedMeta}>
                    {f.name} — {formatWhen(f.uploaded_at)} · {formatBytes(f.size_bytes)}
                  </span>
                  <button
                    type="button"
                    className={styles.deleteButton}
                    disabled={busyKey === `history:${f.name}`}
                    onClick={() => deleteHistory(f.name)}
                  >
                    Delete
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <span className={styles.storedMetaEmpty}>No history files stored yet</span>
          )}
          <div className={styles.filePickerRow}>
            <button
              type="button"
              className={styles.chooseButton}
              disabled={busyKey === 'history'}
              onClick={() => document.getElementById('history-upload-input')?.click()}
            >
              Add file(s)
            </button>
          </div>
          <input
            id="history-upload-input"
            type="file"
            accept=".csv"
            multiple
            aria-label="Stored historical evaluation CSVs"
            className={styles.hiddenInput}
            onChange={(e) => { uploadHistory(Array.from(e.target.files)); e.target.value = '' }}
          />
        </div>
      </div>

      <div className={styles.card}>
        <h2 className={styles.cardTitle}>Run</h2>
        <FilePicker
          label="Section Master override"
          hint={stored?.section_master ? 'Optional — uses the stored file above unless you attach one here.' : 'Required — nothing stored yet.'}
          files={sectionMaster}
          onChange={setSectionMaster}
          required={!stored?.section_master}
        />
        <FilePicker
          label="Nat Sci Core override"
          hint={stored?.nat_sci_core ? 'Optional — uses the stored file above unless you attach one here.' : 'Required — nothing stored yet.'}
          files={natSciCore}
          onChange={setNatSciCore}
          required={!stored?.nat_sci_core}
        />
        <FilePicker
          label="Extra historical evaluation CSVs"
          hint="Optional. Used for this run only, in addition to whatever's stored above."
          multiple
          files={historyFiles}
          onChange={setHistoryFiles}
        />

        {error && <p className={styles.error}>{error}</p>}

        <div className={styles.actions}>
          <button className={styles.submit} onClick={handleRun} disabled={!canRun}>
            {status === 'running' ? 'Running…' : 'Run & download'}
          </button>
          {status === 'done' && <span className={styles.doneMsg}>Downloaded.</span>}
        </div>

        {summary && (
          <div className={styles.summary}>
            <h3 className={styles.summaryTitle}>Run summary</h3>
            <ul className={styles.summaryList}>
              <li>{summary.request_list_rows} section(s) in the Request List</li>
              <li>{summary.gaming_rows} Gaming · {summary.online_rows} Online · {summary.on_ground_rows} On-Ground</li>
              <li>
                {summary.multi_instructor_sections} section(s) ({summary.multi_instructor_rows} row(s)) held
                back for manual review
              </li>
            </ul>
          </div>
        )}
      </div>
    </div>
  )
}
