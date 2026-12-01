import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import TiiClarityForm from './TiiClarityForm.jsx'
import { stubFetchWithTerms, pickTerm, jsonResponse } from '../../test/terms.js'

/** Renders the form with a mocked /config answer and the test term list, and waits for /config. */
async function renderForm(
  props = {},
  configResponse = jsonResponse({ default_terms: [117, 118, 119], beta_configured: true }),
  terms = undefined,
) {
  const fetchMock = stubFetchWithTerms({ terms, other: () => Promise.resolve(configResponse) })
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<TiiClarityForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/tii_clarity_courses/config'))
  return { onSubmit, onAbort }
}

/** Clicks the submit button. */
function submit() {
  fireEvent.click(screen.getByRole('button', { name: 'Scan for Clarity assignments' }))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('TiiClarityForm', () => {
  /** All four fields and the submit button render. */
  it('renders the scan fields', async () => {
    await renderForm()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByLabelText('Canvas instance')).toBeInTheDocument()
    expect(screen.getByLabelText('Terms to scan')).toBeInTheDocument()
    expect(screen.getByLabelText('Concurrency')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Scan for Clarity assignments' })).toBeEnabled()
  })

  /** The hint shows how many default terms the server will scan. */
  it('shows the configured default term count', async () => {
    await renderForm()
    expect(await screen.findByText(/scan all 3 configured terms/)).toBeInTheDocument()
  })

  /** An empty form sends just env=live so the server defaults apply. */
  it('submits only env by default', async () => {
    const { onSubmit } = await renderForm()
    submit()
    expect(onSubmit).toHaveBeenCalledWith({ env: 'live' }, expect.any(Function))
  })

  /** Filled-in fields become numbers; picked terms are sent as numeric IDs. */
  it('includes account, terms and concurrency when filled in', async () => {
    const { onSubmit } = await renderForm()
    await pickTerm('Spring 2026', 'Terms to scan')
    await pickTerm('Fall 2026', 'Terms to scan')
    fireEvent.change(screen.getByLabelText('Account ID'), { target: { value: ' 3 ' } })
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '8' } })
    submit()
    expect(onSubmit).toHaveBeenCalledWith(
      { env: 'live', account_id: 3, concurrency: 8, terms: [117, 120] },
      expect.any(Function),
    )
  })

  /** A non-numeric typed fallback term is caught in the form instead of reaching the server. */
  it('rejects a non-numeric typed fallback term', async () => {
    const { onSubmit } = await renderForm({}, undefined, null)
    await screen.findByText(/Couldn't load the term list/)
    fireEvent.change(screen.getByLabelText('Terms to scan'), { target: { value: '117, fall' } })
    submit()
    expect(screen.getByText(/"fall" is not a term ID/)).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** A non-numeric account id is caught in the form. */
  it('rejects a non-numeric account id', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.change(screen.getByLabelText('Account ID'), { target: { value: 'abc' } })
    submit()
    expect(screen.getByText('Account ID must be a positive whole number.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** Concurrency outside 1-50 is caught by the form's own check, not just the browser's min/max. */
  it('rejects out-of-range concurrency', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '99' } })
    // Submit the form directly: a button click is already blocked by the input's native max=50.
    fireEvent.submit(screen.getByRole('button', { name: 'Scan for Clarity assignments' }).closest('form'))
    expect(screen.getByText(/Concurrency must be a whole number between 1 and 50/)).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** Beta is disabled and labelled when the server has no beta credentials. */
  it('disables beta when it is not configured', async () => {
    await renderForm({}, jsonResponse({ default_terms: [], beta_configured: false }))
    const beta = await screen.findByRole('option', { name: 'Beta (not configured)' })
    expect(beta).toBeDisabled()
  })

  /** Choosing beta sends env=beta. */
  it('submits env=beta when chosen', async () => {
    const { onSubmit } = await renderForm()
    fireEvent.change(screen.getByLabelText('Canvas instance'), { target: { value: 'beta' } })
    submit()
    expect(onSubmit).toHaveBeenCalledWith({ env: 'beta' }, expect.any(Function))
  })

  /** A failed /config request leaves the form usable. */
  it('still works when /config fails', async () => {
    const { onSubmit } = await renderForm({}, jsonResponse({ detail: 'boom' }, { ok: false, status: 500 }))
    submit()
    expect(onSubmit).toHaveBeenCalledWith({ env: 'live' }, expect.any(Function))
  })

  /** While running, inputs are disabled and an Abort button calls onAbort. */
  it('shows a working abort button while running', async () => {
    const { onAbort } = await renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Terms to scan')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Scanning…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })

  /** The error setter handed to onSubmit shows server messages under the form. */
  it('displays an error passed back through onSubmit', async () => {
    const { onSubmit } = await renderForm()
    onSubmit.mockImplementation((_payload, setError) => setError('Input should be a valid integer'))
    submit()
    expect(await screen.findByText('Input should be a valid integer')).toBeInTheDocument()
  })
})
