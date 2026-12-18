import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import TeacherActivityForm from './TeacherActivityForm.jsx'
import { stubFetchWithTerms, pickTerm, jsonResponse } from '../../test/terms.js'

/** Renders the form with a mocked /config answer and the test term list, and waits for /config. */
async function renderForm(props = {}, configResponse = jsonResponse({ auto_login_available: true })) {
  const fetchMock = stubFetchWithTerms({ other: () => Promise.resolve(configResponse) })
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<TeacherActivityForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/teacher_activity_report/config'))
  return { onSubmit, onAbort }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('TeacherActivityForm', () => {
  /** The required and optional basic fields are present. */
  it('renders the term and account fields', async () => {
    await renderForm()
    expect(screen.getByLabelText('Term')).toBeInTheDocument()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Build report' })).toBeEnabled()
  })

  /** Submitting without a term shows an error and doesn't call onSubmit. */
  it('requires a term', async () => {
    const { onSubmit } = await renderForm()
    await screen.findByRole('option', { name: 'Spring 2026' })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(screen.getByText('Select a term.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** Only the term ID is sent when nothing else is filled in. */
  it('submits just the term ID by default', async () => {
    const { onSubmit } = await renderForm()
    await pickTerm('Spring 2026')
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 117 }, expect.any(Function))
  })

  /** Account and advanced fields are converted to numbers/trimmed text and included. */
  it('includes account and advanced options when filled in', async () => {
    const { onSubmit } = await renderForm()
    await pickTerm('Spring 2026')
    fireEvent.change(screen.getByLabelText('Account ID'), { target: { value: ' 3 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    fireEvent.change(screen.getByLabelText('Online-section marker'), { target: { value: ' -ONLINE- ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Build report' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_id: 117, account_id: 3, search_term: '-ONLINE-' },
      expect.any(Function),
    )
  })

  /** Worker counts are left to the server defaults, so no concurrency inputs are offered. */
  it('has no concurrency inputs, even under advanced options', async () => {
    await renderForm()
    fireEvent.click(screen.getByRole('button', { name: 'Show advanced options' }))
    expect(screen.getByLabelText('Online-section marker')).toBeInTheDocument()
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Submissions concurrency')).not.toBeInTheDocument()
  })

  /** When /config says the login isn't configured, a warning names the env vars. */
  it('warns when automatic login is not configured', async () => {
    await renderForm({}, jsonResponse({ auto_login_available: false }))
    expect(await screen.findByText(/Automatic Canvas login isn't configured/)).toBeInTheDocument()
  })

  /** No warning appears when login is configured. */
  it('shows no login warning when configured', async () => {
    await renderForm()
    expect(screen.queryByText(/Automatic Canvas login isn't configured/)).not.toBeInTheDocument()
  })

  /** A failing /config request doesn't falsely claim the login is unconfigured. */
  it('shows no login warning when /config fails', async () => {
    await renderForm({}, jsonResponse({ detail: 'boom' }, { ok: false, status: 500 }))
    expect(screen.queryByText(/Automatic Canvas login isn't configured/)).not.toBeInTheDocument()
  })

  /** While running, inputs are disabled, the button says Running, and Abort calls onAbort. */
  it('disables inputs and offers Abort while running', async () => {
    const { onAbort } = await renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Term')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
