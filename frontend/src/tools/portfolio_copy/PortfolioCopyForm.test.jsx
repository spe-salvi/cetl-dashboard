import { render, screen, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PortfolioCopyForm from './PortfolioCopyForm.jsx'

const PROFILES = [
  { key: 'faculty_awards', label: 'Faculty Awards', source_mode: 'sub_accounts', dest_sub_account_id: 362, default_code_prefix: 'P-' },
  { key: 'tenure_promotion', label: 'Tenure & Promotion', source_mode: 'search', dest_sub_account_id: 368, default_code_prefix: 'P-', code_suffix: '-R', supports_overwrite: true },
]

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(
    <PortfolioCopyForm
      profiles={PROFILES}
      onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false}
      {...props}
    />,
  )
  return { onSubmit, onAbort }
}

describe('PortfolioCopyForm', () => {
  it('defaults to the first profile, its target account and a dry run', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.getByLabelText('Target account ID')).toHaveValue(362)
    expect(screen.getByRole('checkbox', { name: /dry run/i })).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenCalledWith({
      profile: 'faculty_awards', dry_run: true, emails: null, dest_account_id: 362,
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

  describe('course code prefix', () => {
    const toggle = () => screen.getByRole('checkbox', { name: /custom course code prefix/i })

    it('is off by default: no input, and no code_prefix is sent', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      expect(toggle()).not.toBeChecked()
      expect(screen.queryByLabelText('Course code prefix')).not.toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('code_prefix')
    })

    it('when on, shows the input pre-filled with the default and sends the trimmed prefix', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await user.click(toggle())
      const input = screen.getByLabelText('Course code prefix')
      expect(input).toHaveValue('P-')
      await user.clear(input)
      await user.type(input, ' FA27- ')
      expect(screen.getByText(/P-SMITH-PORT becomes FA27-SMITH-PORT/)).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).toMatchObject({ profile: 'faculty_awards', code_prefix: 'FA27-' })
    })

    it.each(['', 'FA 27-', 'FA/27', 'A'.repeat(21)])('rejects prefix %j', async (value) => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await user.click(toggle())
      const input = screen.getByLabelText('Course code prefix')
      await user.clear(input)
      // maxLength stops typing past 20, so set the over-long value directly.
      if (value) fireEvent.change(input, { target: { value } })
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(screen.getByText(/course code prefix must be/i)).toBeInTheDocument()
      expect(onSubmit).not.toHaveBeenCalled()
    })

    it('is offered for Tenure & Promotion, keeping the -R suffix in the example', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
      await user.click(toggle())
      const input = screen.getByLabelText('Course code prefix')
      expect(input).toHaveValue('P-')
      await user.clear(input)
      await user.type(input, 'TP-')
      expect(screen.getByText(/P-SMITH-PORT becomes TP-SMITH-PORT-R/)).toBeInTheDocument()
      await user.type(screen.getByLabelText(/faculty emails/i), 'a@x.edu')
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).toMatchObject({ profile: 'tenure_promotion', code_prefix: 'TP-' })
    })

    it('is not offered for a profile without a default prefix', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm({
        profiles: [{ key: 'fixed', label: 'Fixed', source_mode: 'sub_accounts', dest_sub_account_id: 1, default_code_prefix: null }],
      })
      expect(screen.queryByRole('checkbox', { name: /custom course code prefix/i })).not.toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('code_prefix')
    })

    it('turns off again when the profile changes', async () => {
      const user = userEvent.setup()
      renderForm()
      await user.click(toggle())
      await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
      await user.click(screen.getByRole('button', { name: 'Faculty Awards' }))
      expect(toggle()).not.toBeChecked()
    })
  })

  describe('overwrite', () => {
    const overwriteBox = () => screen.queryByRole('checkbox', { name: /overwrite/i })

    /** Switches to Tenure & Promotion and enters one email. */
    async function pickTenure(user) {
      await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
      await user.type(screen.getByLabelText(/faculty emails/i), 'a@x.edu')
    }

    it('is only offered for Tenure & Promotion, unchecked, and not sent when off', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      expect(overwriteBox()).not.toBeInTheDocument()
      await pickTenure(user)
      expect(overwriteBox()).not.toBeChecked()
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('overwrite')
    })

    it('sends overwrite: true on a dry run without asking for a confirmation word', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
      expect(onSubmit.mock.calls[0][0]).toMatchObject({ profile: 'tenure_promotion', overwrite: true, dry_run: true })
    })

    it('a real overwrite run needs OVERWRITE typed, not COPY', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      expect(screen.getByText(/deletes old ones in live canvas/i)).toBeInTheDocument()

      await user.type(screen.getByLabelText('Type OVERWRITE to confirm'), 'copy')
      await user.click(screen.getByRole('button', { name: 'Run copy' }))
      expect(screen.getByText(/type overwrite in the confirmation box/i)).toBeInTheDocument()
      expect(onSubmit).not.toHaveBeenCalled()

      const confirm = screen.getByLabelText('Type OVERWRITE to confirm')
      await user.clear(confirm)
      await user.type(confirm, 'overwrite')
      await user.click(screen.getByRole('button', { name: 'Run copy' }))
      expect(onSubmit.mock.calls[0][0]).toMatchObject({ overwrite: true, dry_run: false })
    })

    it('the typed confirmation is cleared after each real run, so the next one needs it again', async () => {
      const user = userEvent.setup()
      const { onSubmit } = renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      const confirm = screen.getByLabelText('Type OVERWRITE to confirm')
      await user.type(confirm, 'OVERWRITE')
      await user.click(screen.getByRole('button', { name: 'Run copy' }))
      expect(onSubmit).toHaveBeenCalledTimes(1)
      expect(confirm).toHaveValue('')

      await user.click(screen.getByRole('button', { name: 'Run copy' }))
      expect(onSubmit).toHaveBeenCalledTimes(1)
      expect(screen.getByText(/type overwrite in the confirmation box/i)).toBeInTheDocument()
    })

    it.each([
      ['changing the target account', async (user) => user.type(screen.getByLabelText('Target account ID'), '9')],
      ['turning overwrite off and on', async (user) => { await user.click(overwriteBox()); await user.click(overwriteBox()) }],
      ['turning dry run on and off', async (user) => {
        await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
        await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      }],
    ])('the typed confirmation is cleared by %s', async (_label, change) => {
      const user = userEvent.setup()
      renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      await user.type(screen.getByLabelText('Type OVERWRITE to confirm'), 'OVERWRITE')
      await change(user)
      expect(screen.getByLabelText('Type OVERWRITE to confirm')).toHaveValue('')
    })

    it('starts empty when the page is loaded again', async () => {
      const user = userEvent.setup()
      const { unmount } = render(<PortfolioCopyForm profiles={PROFILES} onSubmit={vi.fn()} onAbort={vi.fn()} disabled={false} running={false} />)
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      await user.type(screen.getByLabelText('Type OVERWRITE to confirm'), 'OVERWRITE')
      unmount()
      renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
      expect(screen.getByLabelText('Type OVERWRITE to confirm')).toHaveValue('')
    })

    it('turns off when switching profile', async () => {
      const user = userEvent.setup()
      renderForm()
      await pickTenure(user)
      await user.click(overwriteBox())
      await user.click(screen.getByRole('button', { name: 'Faculty Awards' }))
      await user.click(screen.getByRole('button', { name: 'Tenure & Promotion' }))
      expect(overwriteBox()).not.toBeChecked()
    })
  })

  it('requires typing COPY before a real run is submitted', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.queryByLabelText('Type COPY to confirm')).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    expect(screen.getByText(/this creates new courses in live canvas/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Run copy' }))
    expect(screen.getByText('Type COPY in the confirmation box to create courses in Canvas.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()

    await user.type(screen.getByLabelText('Type COPY to confirm'), 'copy')
    await user.click(screen.getByRole('button', { name: 'Run copy' }))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ dry_run: false })
  })

  it('offers no Canvas instance choice', () => {
    renderForm()
    expect(screen.queryByRole('button', { name: 'Beta' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Test' })).not.toBeInTheDocument()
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
