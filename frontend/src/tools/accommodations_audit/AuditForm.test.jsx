import { render, screen, fireEvent } from '@testing-library/react'
import AuditForm from './AuditForm.jsx'

/** Renders the form with spy callbacks and returns them. */
function setup(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<AuditForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

/** Types a value into one of the scope inputs by its label. */
function type(label, value) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))

describe('AuditForm', () => {
  it('renders the four scope fields, engine choice, and type checkboxes', () => {
    setup()
    for (const label of ['Term', 'Course', 'Quiz', 'User']) {
      expect(screen.getByLabelText(label)).toBeInTheDocument()
    }
    expect(screen.getByLabelText('Both engines')).toBeChecked()
    expect(screen.getByLabelText('Extra time')).toBeChecked()
    expect(screen.getByLabelText(/Split test/)).toBeChecked()
    expect(screen.getByLabelText('Spell check')).toBeChecked()
    expect(screen.queryByLabelText(/Extra attempts/)).not.toBeInTheDocument()
  })

  it('requires at least one scope field', () => {
    const { onSubmit } = setup()
    submit()
    expect(screen.getByText('Enter at least one scope field.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('requires a course when a quiz is given', () => {
    const { onSubmit } = setup()
    type('Quiz', '48379')
    submit()
    expect(screen.getByText('Quiz requires a course.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('requires a term when the course is a name', () => {
    const { onSubmit } = setup()
    type('Course', 'CHM-115')
    submit()
    expect(screen.getByText(/A course name needs a term/)).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('accepts a course ID without a term', () => {
    const { onSubmit } = setup()
    type('Course', '12977')
    submit()
    expect(onSubmit).toHaveBeenCalled()
  })

  it('requires at least one accommodation type', () => {
    const { onSubmit } = setup()
    type('Course', '12977')
    for (const label of ['Extra time', /Split test/, 'Spell check']) {
      fireEvent.click(screen.getByLabelText(label))
    }
    submit()
    expect(screen.getByText('Select at least one accommodation type.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits trimmed scope fields, the engine, and the chosen types', () => {
    const { onSubmit } = setup()
    type('Term', ' Spring 2026 ')
    type('Course', '  CHM-115 ')
    type('Quiz', 'Midterm')
    fireEvent.click(screen.getByLabelText('Classic only'))
    fireEvent.click(screen.getByLabelText('Spell check'))
    submit()
    expect(onSubmit).toHaveBeenCalledWith(
      { engine: 'classic', types: ['extra_time', 'split_test'], term: 'Spring 2026', course: 'CHM-115', quiz: 'Midterm' },
      expect.any(Function),
    )
  })

  it('offers the whole-term sweep only for a term-only search with a stored report', () => {
    setup({ hasReport: true })
    type('Term', '117')
    expect(screen.getByText('Will check the courses listed in the Center for Student Success report for this term.')).toBeInTheDocument()
    const sweep = screen.getByLabelText(/Sweep the entire term/)
    fireEvent.click(sweep)
    expect(screen.getByText('Will check every course in the term.')).toBeInTheDocument()

    type('Course', '1')
    expect(screen.queryByLabelText(/Sweep the entire term/)).not.toBeInTheDocument()
  })

  it('sends sweep_term only when the sweep box is ticked', () => {
    const { onSubmit } = setup({ hasReport: true })
    type('Term', '117')
    fireEvent.click(screen.getByLabelText(/Sweep the entire term/))
    submit()
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ term: '117', sweep_term: true })
  })

  it('hides the sweep option when no report is stored', () => {
    setup({ hasReport: false })
    type('Term', '117')
    expect(screen.queryByLabelText(/Sweep the entire term/)).not.toBeInTheDocument()
  })

  it('shows a disabled Running button and an Abort button while running', () => {
    const { onAbort } = setup({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    expect(screen.getByLabelText('Term')).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })

  describe('extensions mode', () => {
    const run = () => fireEvent.click(screen.getByRole('button', { name: 'Run report' }))

    it('has no accommodation types or report options', () => {
      setup({ mode: 'extensions', hasReport: true })
      type('Term', '117')
      expect(screen.queryByLabelText('Extra time')).not.toBeInTheDocument()
      expect(screen.queryByLabelText(/Sweep the entire term/)).not.toBeInTheDocument()
      expect(screen.getByText(/later than everyone else's/)).toBeInTheDocument()
    })

    it('submits only the scope and engine', () => {
      const { onSubmit } = setup({ mode: 'extensions' })
      type('User', ' Smith ')
      fireEvent.click(screen.getByLabelText('New only'))
      run()
      expect(onSubmit).toHaveBeenCalledWith({ engine: 'new', user: 'Smith' }, expect.any(Function))
    })

    it('still requires a scope field', () => {
      const { onSubmit } = setup({ mode: 'extensions' })
      run()
      expect(screen.getByText('Enter at least one scope field.')).toBeInTheDocument()
      expect(onSubmit).not.toHaveBeenCalled()
    })
  })
})
