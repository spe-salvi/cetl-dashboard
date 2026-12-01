import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import GkActivityForm from './GkActivityForm.jsx'

const TERMS = [
  { id: 102, name: 'Spring 2027', start_at: '2027-01-10T00:00:00Z' },
  { id: 101, name: 'Spring 2026', start_at: null },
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
  render(<GkActivityForm onSubmit={onSubmit} onAbort={vi.fn()} disabled={false} running={false} {...props} />)
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/gk_student_activity/terms'))
  return { onSubmit }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('GkActivityForm', () => {
  it('loads the spring terms into the dropdown in server order', async () => {
    await renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    const names = screen.getAllByRole('option').map(o => o.textContent)
    expect(names).toEqual(['Select a term…', 'Spring 2027', 'Spring 2026'])
  })

  it('requires a term before submitting', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(screen.getByText('Select a term, or switch to entering a term name.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the selected term id with default concurrency', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '102' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith({ concurrency: 20, term_id: 102 }, expect.any(Function))
  })

  it('submits a typed term name and a custom marker', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.click(screen.getByRole('button', { name: /enter the term name/i }))
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '  Spring 2027 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    fireEvent.change(screen.getByLabelText('GK course marker'), { target: { value: ' -GKC ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { concurrency: 20, term_name: 'Spring 2027', search_term: '-GKC' },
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

  it('rejects out-of-range concurrency', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '102' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '51' } })
    // Submit the form directly: a click would be stopped by the browser's own max=50 check first.
    fireEvent.submit(screen.getByRole('button', { name: 'Build report' }).closest('form'))
    expect(screen.getByText('Concurrency must be between 1 and 50.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('falls back to typing a term ID when the term list cannot load', async () => {
    const { onSubmit } = await renderForm({}, jsonResponse({ detail: 'boom' }, { ok: false }))
    expect(await screen.findByText(/Couldn't load the term list/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '102' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit.mock.calls[0][0].term_id).toBe(102)
  })

  it('says so when there are no spring terms', async () => {
    await renderForm({}, jsonResponse([]))
    expect(await screen.findByRole('option', { name: 'No terms found' })).toBeInTheDocument()
  })

  it('shows Running and an Abort button while a run is in progress', async () => {
    const onAbort = vi.fn()
    await renderForm({ disabled: true, running: true, onAbort })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
