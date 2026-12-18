import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import PlanView, { blueprintSteps, finalChoices } from './PlanView.jsx'
import OutcomeView from './OutcomeView.jsx'

const BP101 = {
  course_id: 10, label: 'BP-THE-101', url: 'https://canvas.test/courses/10', campus: 'main',
  changes: {
    exams: [{ exam: 2, set_dates: true, lock: true, from: 'Nov 8 12:00 AM – Nov 15 11:59 PM',
              to: 'Nov 8 12:00 AM – Nov 14 11:59 PM' }],
    module_move: null,
    remove_other_terms: [{ course_id: 99, course_code: 'THE-101-A', term_name: '2025-2026 - Fall' }],
    notes: [],
  },
}
const BP101GA = { course_id: 11, label: 'BP-THE-101-GA', url: '', campus: 'gaming',
                  changes: { exams: [], module_move: null, remove_other_terms: [], notes: [] } }
const OPTIONS = [{ course_id: 10, label: 'BP-THE-101' }, { course_id: 11, label: 'BP-THE-101-GA' }]
const PLAN = {
  term: { id: 121, name: '2026-2027 - Fall' },
  dates: null,
  courses: ['101'],
  blueprints: [BP101, BP101GA],
  sections: [
    { course_id: 20, course_code: 'THE-101-A', url: '', campus: 'main', published: true,
      current_blueprint_id: 10, current_blueprint: 'BP-THE-101', choice: 10, note: '',
      options: OPTIONS, issues: [], error: null },
    { course_id: 21, course_code: 'THE-101-B', url: '', campus: 'main', published: false,
      current_blueprint_id: null, current_blueprint: '', choice: null, note: 'More than one matching blueprint: pick one',
      options: OPTIONS, issues: ['Not associated with a Catechism Assessment blueprint'], error: null },
  ],
  stats: {},
}

/** PlanView with its choices kept in state, as the page does. */
function Harness({ onApply = () => {}, plan = PLAN }) {
  const [choices, setChoices] = useState({})
  return (
    <PlanView plan={plan} choices={choices}
              onChoose={(s, b) => setChoices(c => ({ ...c, [s]: b }))}
              onApply={() => onApply(choices)} onReset={() => {}} applying={false} />
  )
}

describe('finalChoices / blueprintSteps', () => {
  it('uses the person’s choice where made, including "none"', () => {
    expect(finalChoices(PLAN.sections, {})).toEqual({ 20: 10, 21: null })
    expect(finalChoices(PLAN.sections, { 20: null, 21: 11 })).toEqual({ 20: null, 21: 11 })
  })

  it('lists a blueprint’s changes in order', () => {
    expect(blueprintSteps(BP101, PLAN.sections, { 20: 10, 21: 10 })).toEqual([
      'Exam 2 dates: Nov 8 12:00 AM – Nov 15 11:59 PM → Nov 8 12:00 AM – Nov 14 11:59 PM',
      'Lock Exam 2',
      'Remove 1 course from other terms (THE-101-A)',
      'Add 1 section',
      'Sync',
    ])
  })
})

describe('PlanView', () => {
  it('shows the blueprints in use and the sections with their dropdowns', () => {
    render(<Harness />)
    expect(screen.getByText('Lock Exam 2')).toBeInTheDocument()
    expect(screen.queryByText('BP-THE-101-GA', { selector: 'a, span' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Blueprint for THE-101-A')).toHaveValue('10')
    expect(screen.getByLabelText('Blueprint for THE-101-B')).toHaveValue('')
    expect(screen.getByText('More than one matching blueprint: pick one')).toBeInTheDocument()
    expect(screen.getByText(/1 blueprint and 1 section; 1 section left as they are/)).toBeInTheDocument()
  })

  it('updates the blueprint list as sections are reassigned, and applies the choices', async () => {
    const onApply = vi.fn()
    render(<Harness onApply={onApply} />)
    await userEvent.selectOptions(screen.getByLabelText('Blueprint for THE-101-B'), '11')
    expect(screen.getAllByText('BP-THE-101-GA').length).toBeGreaterThan(1)
    expect(screen.getByText('Add 1 section')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Blueprint for THE-101-A'), '11')
    expect(screen.getByText(/Moves from BP-THE-101/)).toBeInTheDocument()
    expect(screen.getByText(/1 moving to another blueprint/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Apply update' }))
    expect(onApply).toHaveBeenCalledWith({ 20: 11, 21: 11 })
  })

  it('marks a plan prepared on Beta and names Beta on the Apply button', () => {
    render(<Harness plan={{ ...PLAN, instance: { key: 'beta', label: 'Beta', host: 'school.beta.instructure.com' } }} />)
    expect(screen.getByRole('note')).toHaveTextContent('Canvas Beta (school.beta.instructure.com), not live.')
    expect(screen.getByRole('button', { name: 'Apply update on Beta' })).toBeEnabled()
  })

  it('has no Canvas note on Live', () => {
    render(<Harness plan={{ ...PLAN, instance: { key: 'live', label: 'Live', host: 'school.instructure.com' } }} />)
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeInTheDocument()
  })

  it('cannot apply when no section has a blueprint', async () => {
    render(<Harness />)
    await userEvent.selectOptions(screen.getByLabelText('Blueprint for THE-101-A'), '')
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeDisabled()
    expect(screen.getByText('No section has a blueprint, so nothing will change.')).toBeInTheDocument()
  })
})

describe('OutcomeView', () => {
  it('shows each step’s result and what to check by hand', () => {
    const outcome = {
      term: { name: '2026-2027 - Fall' },
      blueprints: [{ course_id: 10, label: 'BP-THE-101', url: '', synced: false, steps: [
        { label: 'Exam 2 dates', ok: false, error: 'Canvas API error 403' },
        { label: 'Sync', ok: false, error: 'Skipped: fix the failed steps above, then sync' },
      ] }],
      sections: [
        { course_id: 20, course_code: 'THE-101-A', url: '', campus: 'gaming', blueprint: 'BP-THE-101',
          steps: [], notes: ['Not cleaned up: its blueprint didn’t sync'] },
        { course_id: 21, course_code: 'THE-101-B', url: '', campus: 'main', blueprint: 'BP-THE-101',
          steps: [{ label: 'Delete duplicate Exam 1 (no lock icon)', ok: true, error: null }], notes: [] },
      ],
    }
    render(<OutcomeView outcome={outcome} onReset={() => {}} />)
    expect(screen.getByText('Not synced')).toBeInTheDocument()
    expect(screen.getByText('Canvas API error 403')).toBeInTheDocument()
    expect(screen.getByText(/1 section needs a look/)).toBeInTheDocument()
    const row = screen.getByText('THE-101-B').closest('tr')
    expect(within(row).getByText(/Delete duplicate Exam 1/)).toBeInTheDocument()
    expect(screen.getByText('Gaming, Austria')).toBeInTheDocument()
  })
})
