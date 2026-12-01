import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ReadyGoForm from './ReadyGoForm.jsx'
import { stubFetchWithTerms, pickTerm, jsonResponse } from '../../test/terms.js'

/** Stubs GET /config with the given body (or a failing response); the term picker gets the test terms. */
function stubConfig(cfg, opts) {
  return stubFetchWithTerms({ other: () => Promise.resolve(jsonResponse(cfg, opts)) })
}

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<ReadyGoForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

const CONFIG = {
  beta_configured: true, default_term: null, default_search_term: '-OL-', default_semester_type: 'fa-sp',
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ReadyGoForm', () => {
  it('renders the inputs and loads defaults from /config', async () => {
    const fetchMock = stubConfig({ ...CONFIG, default_term: 117, default_semester_type: 'summer' })
    renderForm()
    expect(fetchMock).toHaveBeenCalledWith('/api/readygo_feed/config')
    expect(screen.getByLabelText('Term')).toBeInTheDocument()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByLabelText('Canvas instance')).toBeInTheDocument()
    expect(await screen.findByRole('option', { name: 'Configured default term' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Default (summer)' })).toBeInTheDocument()
  })

  it('requires a term when no default term is configured', async () => {
    stubConfig(CONFIG)
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2026' })
    await userEvent.click(screen.getByRole('button', { name: 'Build ReadyGo feed' }))
    expect(screen.getByText('Select a term (no default term is configured).')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits only the fields that were filled in', async () => {
    stubConfig(CONFIG)
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    await userEvent.type(screen.getByLabelText('Account ID'), ' 3 ')
    await userEvent.selectOptions(screen.getByLabelText('Semester type'), 'summer')
    await userEvent.click(screen.getByRole('button', { name: 'Build ReadyGo feed' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { env: 'live', account_id: 3, term_id: 117, semester_type: 'summer' },
      expect.any(Function),
    )
  })

  it('lets a configured default term stand in for a blank term', async () => {
    stubConfig({ ...CONFIG, default_term: 117 })
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Configured default term' })
    await userEvent.click(screen.getByRole('button', { name: 'Build ReadyGo feed' }))
    expect(onSubmit).toHaveBeenCalledWith({ env: 'live' }, expect.any(Function))
  })

  it('disables the beta option when beta is not configured', async () => {
    stubConfig({ ...CONFIG, beta_configured: false })
    renderForm()
    const beta = await screen.findByRole('option', { name: 'Beta (not configured)' })
    expect(beta).toBeDisabled()
  })

  it('keeps built-in defaults when /config returns an error', async () => {
    const fetchMock = stubConfig({ detail: 'boom' }, { ok: false, status: 500 })
    renderForm()
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(screen.getByRole('option', { name: 'Beta' })).not.toBeDisabled()
    expect(screen.getByRole('option', { name: 'Default (fa-sp)' })).toBeInTheDocument()
  })

  it('shows Abort while running and disables the inputs', async () => {
    stubConfig(CONFIG)
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Building feed…' })).toBeDisabled()
    expect(screen.getByLabelText('Term')).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
