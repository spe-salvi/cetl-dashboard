import { render, screen, fireEvent } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PortfolioProvisioningForm, { SingleHireForm, BatchForm } from './PortfolioProvisioningForm.jsx'

/** Renders the single-hire form with spy callbacks and returns them plus rerender. */
function renderSingle(props = {}) {
  const onSubmit = vi.fn()
  const onReset = vi.fn()
  const utils = render(<SingleHireForm onSubmit={onSubmit} onReset={onReset} loading={false} result={null} {...props} />)
  /** Re-render with a new `result` prop, keeping the same callbacks. */
  const setResult = result => utils.rerender(
    <SingleHireForm onSubmit={onSubmit} onReset={onReset} loading={false} result={result} />,
  )
  return { onSubmit, onReset, setResult }
}

/** Renders the batch form with spy callbacks and returns them. */
function renderBatch(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<BatchForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

describe('SingleHireForm', () => {
  it('starts in dry run and labels the button as a preview', () => {
    renderSingle()
    expect(screen.getByRole('checkbox', { name: /Dry run/ })).toBeChecked()
    expect(screen.getByRole('button', { name: 'Preview (dry run)' })).toBeInTheDocument()
  })

  it('requires both professor and department', async () => {
    const { onSubmit } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'jsmith')
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('Enter both a professor and a department.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits trimmed inputs with dry_run true', async () => {
    const { onSubmit } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), '  jsmith ')
    await userEvent.type(screen.getByLabelText('Department'), ' History ')
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenCalledWith({ professor: 'jsmith', department: 'History', dry_run: true })
  })

  it('unchecking dry run relabels the button and submits dry_run false', async () => {
    const { onSubmit } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'jsmith')
    await userEvent.type(screen.getByLabelText('Department'), 'History')
    await userEvent.click(screen.getByRole('checkbox', { name: /Dry run/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Provision course' }))
    expect(onSubmit).toHaveBeenCalledWith({ professor: 'jsmith', department: 'History', dry_run: false })
  })

  it('disables inputs and shows Working while loading', () => {
    renderSingle({ loading: true })
    expect(screen.getByLabelText('Professor')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Working…' })).toBeDisabled()
  })

  it('typing calls onReset so a stale result is cleared', async () => {
    const { onReset } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'a')
    expect(onReset).toHaveBeenCalled()
  })

  it('picking a professor candidate re-submits with user_id_override', async () => {
    const { onSubmit, setResult } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'smith')
    await userEvent.type(screen.getByLabelText('Department'), 'History')
    setResult({ status: 'ambiguous_professor', candidates: [{ id: 100, label: 'John Smith (j@x.edu)' }, { id: 101, label: 'Jane Smith' }] })
    expect(screen.getByText(/Professor is ambiguous/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Jane Smith' }))
    expect(onSubmit).toHaveBeenLastCalledWith({ professor: 'smith', department: 'History', dry_run: true, user_id_override: 101 })
  })

  it('keeps the professor pick when the department is then ambiguous', async () => {
    const { onSubmit, setResult } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'smith')
    await userEvent.type(screen.getByLabelText('Department'), 'Theology')
    setResult({ status: 'ambiguous_professor', candidates: [{ id: 101, label: 'Jane Smith' }] })
    await userEvent.click(screen.getByRole('button', { name: 'Jane Smith' }))
    setResult({ status: 'ambiguous_department', candidates: [{ id: 8, label: 'Theology (Graduate)' }] })
    await userEvent.click(screen.getByRole('button', { name: 'Theology (Graduate)' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      professor: 'smith', department: 'Theology', dry_run: true, user_id_override: 101, sub_account_id_override: 8,
    })
  })

  it('forgets earlier picks once an input is edited', async () => {
    const { onSubmit, setResult } = renderSingle()
    await userEvent.type(screen.getByLabelText('Professor'), 'smith')
    await userEvent.type(screen.getByLabelText('Department'), 'History')
    setResult({ status: 'ambiguous_professor', candidates: [{ id: 101, label: 'Jane Smith' }] })
    await userEvent.click(screen.getByRole('button', { name: 'Jane Smith' }))
    setResult(null)
    await userEvent.type(screen.getByLabelText('Professor'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenLastCalledWith({ professor: 'smithx', department: 'History', dry_run: true })
  })
})

describe('BatchForm', () => {
  it('requires a file', async () => {
    const { onSubmit } = renderBatch()
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText('Choose an Excel file.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the file with default options: dry run and search modes', async () => {
    const { onSubmit } = renderBatch()
    const file = new File(['x'], 'hires.xlsx')
    await userEvent.upload(screen.getByLabelText('Excel file'), file)
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(onSubmit).toHaveBeenCalledWith(
      file, { dry_run: true, professor_mode: 'search', department_mode: 'search' }, expect.any(Function),
    )
  })

  it('submits ID modes and a live run when chosen', async () => {
    const { onSubmit } = renderBatch()
    const file = new File(['x'], 'hires.xlsx')
    await userEvent.upload(screen.getByLabelText('Excel file'), file)
    await userEvent.click(screen.getByRole('radio', { name: 'Canvas user ID' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Sub-account ID' }))
    await userEvent.click(screen.getByRole('checkbox', { name: /Dry run/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Run batch' }))
    expect(onSubmit.mock.calls[0][1]).toEqual({ dry_run: false, professor_mode: 'id', department_mode: 'id' })
  })

  it('shows a server-side form error passed back through setError', async () => {
    const onSubmit = vi.fn((file, options, setError) => setError('The uploaded sheet is missing required column(s): department.'))
    render(<BatchForm onSubmit={onSubmit} onAbort={vi.fn()} disabled={false} running={false} />)
    await userEvent.upload(screen.getByLabelText('Excel file'), new File(['x'], 'a.xlsx'))
    await userEvent.click(screen.getByRole('button', { name: 'Preview (dry run)' }))
    expect(screen.getByText(/missing required column/)).toBeInTheDocument()
  })

  it('shows Abort while running and calls onAbort', async () => {
    const { onAbort } = renderBatch({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})

describe('PortfolioProvisioningForm', () => {
  it('shows the form for the active tab and reports tab clicks', () => {
    const onTabChange = vi.fn()
    render(
      <PortfolioProvisioningForm
        tab="single"
        onTabChange={onTabChange}
        singleProps={{ onSubmit: vi.fn(), onReset: vi.fn(), loading: false, result: null }}
        batchProps={{ onSubmit: vi.fn(), onAbort: vi.fn(), disabled: false, running: false }}
      />,
    )
    expect(screen.getByLabelText('Professor')).toBeInTheDocument()
    expect(screen.queryByLabelText('Excel file')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Batch' }))
    expect(onTabChange).toHaveBeenCalledWith('batch')
  })
})
