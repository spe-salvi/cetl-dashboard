import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import MsLtiForm from './MsLtiForm.jsx'
import { stubFetchWithTerms, pickTerm, jsonResponse } from '../../test/terms.js'

/** Replaces fetch so /config gets a canned response and the term picker gets the test terms. */
function mockConfigFetch(body = { beta_configured: true }) {
  return stubFetchWithTerms({ other: () => Promise.resolve(jsonResponse(body)) })
}

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<MsLtiForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('MsLtiForm', () => {
  /** All four inputs render and the config endpoint is queried on mount. */
  it('renders the inputs and loads the beta config', async () => {
    const fetchMock = mockConfigFetch()
    renderForm()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByLabelText('Term')).toBeInTheDocument()
    expect(screen.getByLabelText('Canvas instance')).toBeInTheDocument()
    expect(screen.getByLabelText('Concurrency')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/ms_lti_report/config')
    await waitFor(() => expect(screen.getByRole('option', { name: 'Beta' })).toBeEnabled())
  })

  /** When beta isn't configured, the Beta option is disabled and labelled. */
  it('disables Beta when the server says it is not configured', async () => {
    mockConfigFetch({ beta_configured: false })
    renderForm()
    const beta = await screen.findByRole('option', { name: 'Beta (not configured)' })
    expect(beta).toBeDisabled()
  })

  /** Submitting with no term shows an error and doesn't call onSubmit. */
  it('requires a term', async () => {
    mockConfigFetch()
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2026' })
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(screen.getByText('Select a term.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** A non-numeric account ID is caught before submitting. */
  it('rejects a non-numeric account ID', async () => {
    mockConfigFetch()
    const { onSubmit } = renderForm()
    await userEvent.type(screen.getByLabelText('Account ID'), 'abc')
    await pickTerm('Spring 2026')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(screen.getByText('Account ID must be a number.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** Concurrency outside 1-100 fails the input's min/max constraint, so the form never submits. */
  it('rejects concurrency out of range', async () => {
    mockConfigFetch()
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    await userEvent.type(screen.getByLabelText('Concurrency'), '500')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(screen.getByLabelText('Concurrency')).toBeInvalid()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** A minimal submission sends only term_id and env. */
  it('submits term_id and env with optional fields omitted', async () => {
    mockConfigFetch()
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 117, env: 'live' }, expect.any(Function))
  })

  /** Every filled field is converted to a number and included. */
  it('submits all fields as numbers when filled in', async () => {
    mockConfigFetch()
    const { onSubmit } = renderForm()
    await userEvent.type(screen.getByLabelText('Account ID'), ' 5 ')
    await pickTerm('Spring 2026')
    await waitFor(() => expect(screen.getByRole('option', { name: 'Beta' })).toBeEnabled())
    await userEvent.selectOptions(screen.getByLabelText('Canvas instance'), 'beta')
    await userEvent.type(screen.getByLabelText('Concurrency'), '8')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_id: 117, env: 'beta', account_id: 5, concurrency: 8 }, expect.any(Function),
    )
  })

  /** While running, the button shows progress text and an Abort button calls onAbort. */
  it('shows Scanning and an Abort button while running', async () => {
    mockConfigFetch()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Scanning…' })).toBeDisabled()
    expect(screen.getByLabelText('Term')).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
