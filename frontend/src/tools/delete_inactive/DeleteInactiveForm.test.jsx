import { render, screen, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import DeleteInactiveForm from './DeleteInactiveForm.jsx'

const TERMS = [
  { key: 'orgs', label: 'Student Organizations (sub-account 204)', include_orgs: false },
  { key: 'fall-main', label: 'Fall 2026 — Main Campus', include_orgs: true },
]

/** Replaces fetch so the form's term-list request gets a canned response. */
function mockTermsFetch({ ok = true, body = TERMS } = {}) {
  const fetchMock = vi.fn().mockResolvedValue({ ok, json: async () => body })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(
    <DeleteInactiveForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />,
  )
  return { onSubmit, onAbort }
}

/** Waits for the term list and picks one term from the dropdown. */
async function pickTerm(user, label = 'Student Organizations (sub-account 204)') {
  await screen.findByRole('option', { name: label })
  await user.selectOptions(screen.getByLabelText('Term'), label)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('DeleteInactiveForm', () => {
  it('loads the term list from the terms endpoint into the dropdown', async () => {
    const fetchMock = mockTermsFetch()
    renderForm()
    expect(fetchMock).toHaveBeenCalledWith('/api/delete_inactive/terms')
    expect(await screen.findByRole('option', { name: 'Fall 2026 — Main Campus' })).toBeInTheDocument()
  })

  it('says so when the term list cannot be loaded', async () => {
    mockTermsFetch({ ok: false })
    renderForm()
    expect(await screen.findByText('Could not load the term list.')).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Term list unavailable' })).toBeInTheDocument()
  })

  it('notes when the chosen term also sweeps student org courses', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    renderForm()
    await pickTerm(user, 'Fall 2026 — Main Campus')
    expect(screen.getByText(/also sweeps student org courses/)).toBeInTheDocument()
  })

  it('defaults to a dry run with a Preview button and no confirmation box', async () => {
    mockTermsFetch()
    renderForm()
    expect(screen.getByRole('checkbox', { name: /dry run/i })).toBeChecked()
    expect(screen.getByRole('button', { name: 'Preview (dry run)' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Type DELETE to confirm')).not.toBeInTheDocument()
  })

  it('blocks submit until a term is selected', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('Select a term.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits a dry-run payload with default options', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_key: 'orgs', dry_run: true, concurrency: 20 },
      expect.any(Function),
    )
  })

  it('shows the permanent-deletion warning when dry run is unticked', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    renderForm()
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    expect(screen.getByText('This permanently deletes Canvas enrollments.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete inactive enrollments' })).toBeInTheDocument()
  })

  it('refuses a real deletion until DELETE is typed', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    await user.type(screen.getByLabelText('Type DELETE to confirm'), 'DELET')
    await user.click(screen.getByRole('button', { name: 'Delete inactive enrollments' }))
    expect(screen.getByText('Type DELETE in the confirmation box to run a real deletion.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits dry_run false once DELETE is typed (case-insensitive, trimmed)', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    await user.type(screen.getByLabelText('Type DELETE to confirm'), ' delete ')
    await user.click(screen.getByRole('button', { name: 'Delete inactive enrollments' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_key: 'orgs', dry_run: false, concurrency: 20 },
      expect.any(Function),
    )
  })

  it('clears the confirmation when dry run is toggled back on and off', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    const dryRun = screen.getByRole('checkbox', { name: /dry run/i })
    await user.click(dryRun)
    await user.type(screen.getByLabelText('Type DELETE to confirm'), 'DELETE')
    await user.click(dryRun)
    await user.click(dryRun)
    expect(screen.getByLabelText('Type DELETE to confirm')).toHaveValue('')
    await user.click(screen.getByRole('button', { name: 'Delete inactive enrollments' }))
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('includes a trimmed cutoff from the advanced options', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    await user.click(screen.getByRole('button', { name: 'Advanced options' }))
    await user.type(screen.getByLabelText(/Cutoff/), '  2026-05-12  ')
    await user.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit.mock.calls[0][0]).toEqual({
      term_key: 'orgs', dry_run: true, concurrency: 20, cutoff: '2026-05-12',
    })
  })

  it('rejects a concurrency outside 1–50', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm(user)
    const concurrency = screen.getByLabelText('Concurrency')
    await user.clear(concurrency)
    await user.type(concurrency, '99')
    fireEvent.submit(concurrency.closest('form'))
    expect(screen.getByText('Concurrency must be between 1 and 50.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows Running and an Abort button while a run is in progress', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /dry run/i })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
