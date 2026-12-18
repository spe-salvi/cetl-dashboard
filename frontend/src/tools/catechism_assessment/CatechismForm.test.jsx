import { render, screen, fireEvent } from '@testing-library/react'
import CatechismForm, { validateDates } from './CatechismForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

const DATES = {
  main: {
    exam1: { open: '2026-09-06', close: '2026-09-12' },
    exam2: { open: '2026-11-08', close: '2026-11-14' },
  },
  gaming: {
    exam1: { open: '2026-09-06', close: '2026-09-12' },
    exam2: { open: '2026-11-08', close: '2026-11-18' },
  },
}
const INSTANCES = [
  { key: 'live', label: 'Live', host: 'school.instructure.com', configured: true },
  { key: 'beta', label: 'Beta', host: 'school.beta.instructure.com', configured: true },
  { key: 'test', label: 'Test', host: null, configured: false },
]
const LABELS = { main: 'Main campus & online', gaming: 'Gaming, Austria' }

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<CatechismForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

/** Types `dates` (default DATES) into the eight date fields. */
function fillDates(dates = DATES) {
  for (const [campus, exams] of Object.entries(dates)) {
    for (const [exam, ends] of Object.entries(exams)) {
      for (const [end, value] of Object.entries(ends)) {
        const label = `${LABELS[campus]} Exam ${exam.slice(-1)} ${end === 'open' ? 'opens' : 'closes'}`
        fireEvent.change(screen.getByLabelText(label), { target: { value } })
      }
    }
  }
}

/** Clicks Run review. */
function submit() {
  fireEvent.click(screen.getByRole('button', { name: 'Run review' }))
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('validateDates', () => {
  it('accepts complete, ordered dates', () => {
    expect(validateDates(DATES)).toBe('')
  })

  it('names the first missing or out-of-order date', () => {
    expect(validateDates({ ...DATES, gaming: { ...DATES.gaming, exam2: { open: '2026-11-08', close: '' } } }))
      .toBe('Enter both dates for Gaming, Austria Exam 2.')
    expect(validateDates({ ...DATES, main: { ...DATES.main, exam1: { open: '2026-09-13', close: '2026-09-12' } } }))
      .toBe('Main campus & online Exam 1 closes before it opens.')
    expect(validateDates({ ...DATES, main: { ...DATES.main, exam2: { open: '2026-09-12', close: '2026-11-14' } } }))
      .toBe('Main campus & online Exam 2 must open after Exam 1 closes.')
  })
})

describe('CatechismForm', () => {
  it('has eight date fields, four per campus', async () => {
    renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    expect(screen.getByRole('group', { name: 'Main campus & online' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Gaming, Austria' })).toBeInTheDocument()
    expect(document.querySelectorAll('input[type="date"]')).toHaveLength(8)
  })

  it('requires a term', async () => {
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    fillDates()
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('Pick a term.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('requires the dates', async () => {
    const { onSubmit } = renderForm()
    await pickTerm('Fall 2026')
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('Enter both dates for Main campus & online Exam 1.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the term as a number and all eight dates', async () => {
    const { onSubmit } = renderForm()
    await pickTerm('Fall 2026')
    fillDates()
    submit()
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 120, dates: DATES }, expect.any(Function))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('rejects a typed term ID that is not a whole number', async () => {
    stubFetchWithTerms({ terms: null })
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '12a' } })
    fillDates()
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('The term ID must be a whole number.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows a server message passed back through setFormError', async () => {
    const onSubmit = vi.fn((_payload, setFormError) => setFormError('Exam 2 must open after Exam 1 closes'))
    renderForm({ onSubmit })
    await pickTerm('Fall 2026')
    fillDates()
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('Exam 2 must open after Exam 1 closes')
  })

  it('disables the dates and shows Abort while running', () => {
    const { onAbort } = renderForm({ running: true, disabled: true })
    expect(screen.getByLabelText('Gaming, Austria Exam 2 closes')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })

  it('update mode: ticks all three courses and submits the ticked ones', async () => {
    const { onSubmit } = renderForm({ mode: 'update' })
    await pickTerm('Fall 2026')
    fillDates()
    fireEvent.click(screen.getByLabelText('THE-110'))
    fireEvent.click(screen.getByRole('button', { name: 'Prepare update' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_id: 120, dates: DATES, courses: ['101', '115'] }, expect.any(Function))
  })

  it('update mode: needs at least one course', async () => {
    const { onSubmit } = renderForm({ mode: 'update' })
    await pickTerm('Fall 2026')
    fillDates()
    for (const course of ['THE-101', 'THE-110', 'THE-115']) fireEvent.click(screen.getByLabelText(course))
    fireEvent.click(screen.getByRole('button', { name: 'Prepare update' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Tick at least one course.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('review mode has no course boxes', () => {
    renderForm()
    expect(screen.queryByLabelText('THE-110')).not.toBeInTheDocument()
  })

  it('has no Canvas choice unless more than one instance is offered', () => {
    renderForm({ instances: INSTANCES.slice(0, 1) })
    expect(screen.queryByRole('group', { name: 'Canvas' })).not.toBeInTheDocument()
  })

  it('runs on Live by default, sending no instance', async () => {
    const { onSubmit } = renderForm({ instances: INSTANCES })
    expect(screen.getByRole('button', { name: 'Live' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Test' })).toBeDisabled()
    await pickTerm('Fall 2026')
    fillDates()
    submit()
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 120, dates: DATES }, expect.any(Function))
  })

  it('sends the chosen instance and names it on the button, in both modes', async () => {
    const { onSubmit } = renderForm({ instances: INSTANCES, mode: 'update' })
    fireEvent.click(screen.getByRole('button', { name: 'Beta' }))
    expect(screen.getByText(/Runs against school\.beta\.instructure\.com/)).toBeInTheDocument()
    await pickTerm('Fall 2026')
    fillDates()
    fireEvent.click(screen.getByRole('button', { name: 'Prepare update on Beta' }))
    expect(onSubmit).toHaveBeenCalledWith(
      { term_id: 120, dates: DATES, courses: ['101', '110', '115'], instance: 'beta' }, expect.any(Function))
  })

})
