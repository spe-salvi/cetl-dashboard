import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import GradebookExportForm from './GradebookExportForm.jsx'
import { stubFetchWithTerms, pickTerm, jsonResponse } from '../../test/terms.js'

/** Replaces fetch so /config gets a canned auto-login answer and the term picker gets the test terms. */
function mockConfigFetch(autoLogin = true, terms) {
  return stubFetchWithTerms({
    terms,
    other: () => Promise.resolve(jsonResponse({ auto_login_available: autoLogin })),
  })
}

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<GradebookExportForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

/** Types the same password into both password fields. */
async function typePasswords(user, pw = 'hunter2', confirm = pw) {
  await user.type(screen.getByLabelText('Archive Password'), pw)
  await user.type(screen.getByLabelText('Confirm Password'), confirm)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('GradebookExportForm', () => {
  it('asks the backend whether automatic login is configured', async () => {
    const fetchMock = mockConfigFetch()
    renderForm()
    await act(async () => {})   // let the /config answer land
    expect(fetchMock).toHaveBeenCalledWith('/api/gradebook_export/config')
  })

  it('warns when automatic Canvas login is not configured', async () => {
    mockConfigFetch(false)
    renderForm()
    expect(await screen.findByText(/Automatic Canvas login isn't configured/)).toBeInTheDocument()
  })

  it('shows no login warning when automatic login is available', async () => {
    mockConfigFetch(true)
    renderForm()
    await act(async () => {})   // let the /config answer land
    expect(screen.queryByText(/Automatic Canvas login isn't configured/)).not.toBeInTheDocument()
  })

  it('requires an archive password', async () => {
    mockConfigFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: /Export Gradebooks/ }))
    expect(screen.getByText('Enter a password for the archive.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects mismatched passwords', async () => {
    mockConfigFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await typePasswords(user, 'one', 'two')
    await user.click(screen.getByRole('button', { name: /Export Gradebooks/ }))
    expect(screen.getByText("The archive passwords don't match.")).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits without a term id when the term is left blank', async () => {
    mockConfigFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await typePasswords(user)
    await user.click(screen.getByRole('button', { name: /Export Gradebooks/ }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit.mock.calls[0][0]).toEqual({ stop_on_error: false, archive_password: 'hunter2' })
  })

  it('submits the picked term as a numeric ID and the stop-on-error choice', async () => {
    mockConfigFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    await typePasswords(user)
    await user.click(screen.getByRole('checkbox', { name: /Stop on first course failure/ }))
    await user.click(screen.getByRole('button', { name: /Export Gradebooks/ }))
    expect(onSubmit.mock.calls[0][0]).toEqual({ stop_on_error: true, archive_password: 'hunter2', term_id: 117 })
  })

  it('offers an All terms choice', async () => {
    mockConfigFetch()
    renderForm()
    expect(await screen.findByRole('option', { name: 'All terms' })).toBeInTheDocument()
  })

  it('rejects a typed fallback term id that is not a positive whole number', async () => {
    mockConfigFetch(true, null)
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    await user.type(screen.getByLabelText('Term'), '-3')
    await typePasswords(user)
    await user.click(screen.getByRole('button', { name: /Export Gradebooks/ }))
    expect(screen.getByText('Term ID must be a positive whole number.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows Abort while running and disables the inputs', async () => {
    mockConfigFetch()
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    expect(screen.getByLabelText('Archive Password')).toBeDisabled()
    expect(screen.getByLabelText('Term')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalledTimes(1)
  })
})
