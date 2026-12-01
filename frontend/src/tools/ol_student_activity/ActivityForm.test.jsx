import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ActivityForm from './ActivityForm.jsx'

const TERMS = [
  { id: 101, name: 'Fall 2026', start_at: '2026-08-24T00:00:00Z' },
  { id: 102, name: 'Spring 2027', start_at: null },
]

/** Builds a minimal fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true } = {}) {
  return { ok, json: async () => body }
}

/** Renders the form with a mocked term list and waits for it to load. */
async function renderForm(props = {}, termsResponse = jsonResponse(TERMS)) {
  const fetchMock = vi.fn().mockResolvedValue(termsResponse)
  vi.stubGlobal('fetch', fetchMock)
  const onSubmit = vi.fn()
  render(<ActivityForm onSubmit={onSubmit} onAbort={vi.fn()} disabled={false} running={false} {...props} />)
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/terms'))
  return { onSubmit, fetchMock }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ActivityForm', () => {
  it('loads the term list into the dropdown', async () => {
    await renderForm()
    expect(await screen.findByRole('option', { name: 'Fall 2026' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
    expect(screen.getByLabelText('Term')).not.toBeDisabled()
  })

  it('reloads the term list for a typed account ID', async () => {
    const { fetchMock } = await renderForm()
    await screen.findByRole('option', { name: 'Fall 2026' })
    fireEvent.change(screen.getByLabelText('Account ID'), { target: { value: '55' } })
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/terms?account_id=55'))
  })

  it('requires a term before submitting', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(screen.getByText('Select a term, or switch to entering a term name.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the selected term id with level and default concurrency', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: /Fall 2026/ })
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '101' } })
    fireEvent.change(screen.getByLabelText('Academic level'), { target: { value: 'grad' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { level: 'grad', concurrency: 20, submission_concurrency: 5, term_id: 101 },
      expect.any(Function),
    )
  })

  it('submits a typed term name and only the advanced fields that were filled in', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.click(screen.getByRole('button', { name: /enter the term name/i }))
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '  Fall 2026 ' } })
    fireEvent.change(screen.getByLabelText('Account ID'), { target: { value: '7' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    fireEvent.change(screen.getByLabelText('Failing threshold'), { target: { value: '70' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { level: 'both', concurrency: 20, submission_concurrency: 5, term_name: 'Fall 2026', account_id: 7, failing_threshold: 70 },
      expect.any(Function),
    )
  })

  it('rejects an empty typed term name', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.click(screen.getByRole('button', { name: /enter the term name/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(screen.getByText('Enter a term name.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects out-of-range concurrency values', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: /Fall 2026/ })
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '101' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    fireEvent.change(screen.getByLabelText('Submissions concurrency'), { target: { value: '21' } })
    // Submit the form directly: a click would be stopped by the browser's own max=20 check first.
    fireEvent.submit(screen.getByRole('button', { name: 'Build report' }).closest('form'))
    expect(screen.getByText('Submissions concurrency must be between 1 and 20.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows a server-side error passed back through setError', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: /Fall 2026/ })
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '101' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    const setError = onSubmit.mock.calls[0][1]
    await waitFor(() => setError('Value error, Provide exactly one of term_id or term_name.'))
    expect(await screen.findByText('Value error, Provide exactly one of term_id or term_name.')).toBeInTheDocument()
  })

  it('falls back to typing a term ID when the term list cannot load', async () => {
    const { onSubmit } = await renderForm({}, jsonResponse({ detail: 'boom' }, { ok: false }))
    expect(await screen.findByText(/Couldn't load the term list/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '101' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit.mock.calls[0][0].term_id).toBe(101)
  })

  it('does not stay stuck on "Loading terms" when the account has no terms', async () => {
    await renderForm({}, jsonResponse([]))
    expect(await screen.findByRole('option', { name: 'No terms found' })).toBeInTheDocument()
    expect(screen.getByLabelText('Term')).not.toBeDisabled()
  })

  it('shows Running and an Abort button while a run is in progress', async () => {
    const onAbort = vi.fn()
    await renderForm({ disabled: true, running: true, onAbort })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
