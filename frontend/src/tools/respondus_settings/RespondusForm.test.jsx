import { render, screen, fireEvent } from '@testing-library/react'
import RespondusForm from './RespondusForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<RespondusForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('RespondusForm', () => {
  it('renders the term picker and no concurrency input', async () => {
    renderForm()
    expect(await screen.findByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
    expect(screen.getByLabelText('Terms')).toBeInTheDocument()
    expect(screen.getByLabelText('Courses')).toHaveValue('online')
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Abort' })).not.toBeInTheDocument()
  })

  it('requires at least one term', async () => {
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Pick at least one term.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects typed fallback term IDs that are not whole numbers', async () => {
    stubFetchWithTerms({ terms: null })
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    fireEvent.change(screen.getByLabelText('Terms'), { target: { value: '117, 1.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Term IDs must be whole numbers.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the picked terms as numeric IDs', async () => {
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026', 'Terms')
    await pickTerm('Fall 2026', 'Terms')
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_ids: [117, 120], delivery: 'online' }, expect.any(Function),
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('has no Canvas choice unless more than one instance is offered', () => {
    renderForm({ instances: [{ key: 'live', label: 'Live', host: 'x', configured: true }] })
    expect(screen.queryByRole('group', { name: 'Canvas' })).not.toBeInTheDocument()
  })

  it('runs on Live by default and sends the chosen instance otherwise', async () => {
    const instances = [
      { key: 'live', label: 'Live', host: 'school.instructure.com', configured: true },
      { key: 'beta', label: 'Beta', host: 'school.beta.instructure.com', configured: true },
      { key: 'test', label: 'Test', host: null, configured: false },
    ]
    const { onSubmit } = renderForm({ instances })
    expect(screen.getByRole('group', { name: 'Canvas' })).toBeInTheDocument()
    expect(screen.getByText(/Live Canvas\. Choose Beta or Test/)).toBeInTheDocument()
    await pickTerm('Spring 2026', 'Terms')
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit).toHaveBeenLastCalledWith({ term_ids: [117], delivery: 'online' }, expect.any(Function))

    fireEvent.click(screen.getByRole('button', { name: 'Beta' }))
    expect(screen.getByText(/Runs against school\.beta\.instructure\.com/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Run audit on Beta' }))
    expect(onSubmit).toHaveBeenLastCalledWith(
      { term_ids: [117], delivery: 'online', instance: 'beta' }, expect.any(Function))
  })

  it.each([
    ['On-ground only (includes hybrid)', 'on_ground'],
    ['Both online and on-ground', 'all'],
  ])('submits the %s course choice', async (label, value) => {
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026', 'Terms')
    fireEvent.change(screen.getByLabelText('Courses'), { target: { value } })
    expect(screen.getByRole('option', { name: label }).selected).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_ids: [117], delivery: value }, expect.any(Function),
    )
  })

  it('shows a server-side message passed back through the setter', async () => {
    const { onSubmit } = renderForm()
    onSubmit.mockImplementation((_payload, setFormError) => setFormError('Server says no'))
    await pickTerm('Spring 2026', 'Terms')
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Server says no')
  })

  it('disables inputs and shows Abort while running', () => {
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Terms')).toBeDisabled()
    expect(screen.getByLabelText('Courses')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
