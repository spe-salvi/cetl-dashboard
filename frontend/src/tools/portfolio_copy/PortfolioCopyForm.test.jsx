import { render, screen, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PortfolioCopyForm from './PortfolioCopyForm.jsx'

const PROFILES = [
  { key: 'faculty_awards', label: 'Faculty Awards', source_mode: 'sub_accounts', dest_sub_account_id: 362 },
  { key: 'tenure_promotion', label: 'Tenure & Promotion', source_mode: 'search', dest_sub_account_id: 368 },
]

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(
    <PortfolioCopyForm
      profiles={PROFILES} betaConfigured={false} testConfigured={false}
      onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false}
      {...props}
    />,
  )
  return { onSubmit, onAbort }
}

describe('PortfolioCopyForm', () => {
  it('defaults to the first profile, its target account, live and a dry run', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.getByLabelText('Target account ID')).toHaveValue(362)
    expect(screen.getByRole('checkbox', { name: /dry run/i })).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenCalledWith({
      profile: 'faculty_awards', dry_run: true, env: 'live', emails: null, dest_account_id: 362,
    }, expect.any(Function))
  })

  it('shows the email box only for the search-mode profile and sends trimmed emails', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.queryByLabelText(/faculty emails/i)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
    expect(screen.getByLabelText('Target account ID')).toHaveValue(368)
    await user.type(screen.getByLabelText(/faculty emails/i), '  jsmith@x.edu \n\najones@x.edu')
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      profile: 'tenure_promotion', emails: ['jsmith@x.edu', 'ajones@x.edu'], dest_account_id: 368,
    })
  })

  it('blocks a search-mode run with no emails', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('Enter at least one faculty email address.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it.each(['', '0', '-3', '1.5'])('rejects target account %j', async (value) => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    const input = screen.getByLabelText('Target account ID')
    await user.clear(input)
    if (value) await user.type(input, value)
    // Submit the form directly: the browser's own min="1" check would otherwise stop the click first.
    fireEvent.submit(screen.getByRole('button', { name: 'Preview (dry run)' }).closest('form'))
    expect(screen.getByText('Target account ID must be a positive whole number.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('sends an overridden target account', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    const input = screen.getByLabelText('Target account ID')
    await user.clear(input)
    await user.type(input, '500')
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit.mock.calls[0][0].dest_account_id).toBe(500)
  })

  it('requires typing COPY before a real run is submitted', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.queryByLabelText('Type COPY to confirm')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    expect(screen.getByText(/this creates new courses in canvas/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Run copy' }))
    expect(screen.getByText('Type COPY in the confirmation box to create courses in Canvas.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()

    await user.type(screen.getByLabelText('Type COPY to confirm'), 'copy')
    await user.click(screen.getByRole('button', { name: 'Run copy' }))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ dry_run: false })
  })

  it('disables beta and test until they are configured', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm({ betaConfigured: true })
    expect(screen.getByRole('button', { name: 'Test' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Beta' }))
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit.mock.calls[0][0].env).toBe('beta')
  })

  it('shows an error when no profiles loaded', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm({ profiles: [] })
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('No profiles are available.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows a server validation message passed back through setFormError', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn((payload, setFormError) => setFormError('Unknown profile'))
    renderForm({ onSubmit })
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('Unknown profile')).toBeInTheDocument()
  })

  it('while running, disables inputs and offers Abort', async () => {
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    expect(screen.getByLabelText('Target account ID')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
