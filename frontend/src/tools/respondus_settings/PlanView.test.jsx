import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import PlanView from './PlanView.jsx'
import OutcomeView from './OutcomeView.jsx'

const SOURCE = { course_id: 1411, name: 'E-Learning File Sharing', url: 'https://canvas.test/courses/1411',
                 module: 'Respondus Lockdown Browser', missing: [] }
const BIO = {
  course_id: 50, sis_course_id: '202610-BIO-133-OL-A', course_name: 'Biology', url: 'https://canvas.test/courses/50',
  engines: ['Classic'], error: null, notes: [],
  issues: ['Classic Practice Quiz is Missing!'],
  actions: [
    { kind: 'enable_tab', label: 'Turn on the LockDown Browser tab' },
    { kind: 'copy_quiz', label: 'Copy the practice quiz “Test out…” from E-Learning File Sharing' },
  ],
}
const HST = { ...BIO, course_id: 52, sis_course_id: '202610-HST-105-OL-A', course_name: 'History',
              engines: ['New Quizzes'], actions: [{ kind: 'publish_module', label: 'Publish the module' }] }
const DONE = { ...BIO, course_id: 53, sis_course_id: '202610-ENG-101-OL-A', course_name: 'English', actions: [],
               issues: [], notes: [],
               review: ['“Lockdown check” is in the Respondus module but the course has no New Quizzes exams'] }
const PLAN = {
  source: SOURCE,
  courses: [BIO, HST, DONE, { ...BIO, course_id: 54, sis_course_id: 'X', actions: [], error: '403 Forbidden' }],
  stats: { courses: 10, with_exams: 3, to_change: 2, changes: 3, no_exams: 6, failed: 1, to_review: 2 },
}

/** PlanView with the left-out courses kept in state, as the page does. */
function Harness({ onApply = () => {}, plan = PLAN }) {
  const [skip, setSkip] = useState([])
  return (
    <PlanView plan={plan} skip={skip}
              onToggle={id => setSkip(s => (s.includes(id) ? s.filter(x => x !== id) : [...s, id]))}
              onSetSkip={setSkip} onApply={() => onApply(skip)} onReset={() => {}} applying={false} />
  )
}

describe('PlanView', () => {
  it('lists each course to change with its changes and current issues', () => {
    render(<Harness />)
    expect(screen.getByRole('heading', { name: 'Update: 3 courses with Respondus exams' })).toBeInTheDocument()
    expect(screen.getByText(/6 courses without any are left alone/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'E-Learning File Sharing' })).toHaveAttribute('href', SOURCE.url)
    expect(screen.getByText('Turn on the LockDown Browser tab')).toBeInTheDocument()
    expect(screen.getByText('Publish the module')).toBeInTheDocument()
    expect(screen.getAllByText('Classic Practice Quiz is Missing!')).toHaveLength(2)
    expect(screen.getByText(/could not be read \(403 Forbidden\)/)).toBeInTheDocument()
    expect(screen.getByText(/1 course already set up \(1 to check by hand\)/)).toBeInTheDocument()
    expect(screen.getByText(/2 courses, 3 changes\./)).toBeInTheDocument()
  })

  it('marks the courses to check by hand', () => {
    const plan = { ...PLAN, courses: [{ ...BIO, review: ['“Respondus Practice” is taken to be the practice quiz'] },
                                      HST, DONE] }
    render(<Harness plan={plan} />)
    expect(screen.getByText(/are marked/)).toHaveTextContent('(2 courses)')
    expect(screen.getAllByText('Check by hand')).toHaveLength(3)  // the intro, BIO and English
    expect(screen.getByText('“Respondus Practice” is taken to be the practice quiz')).toBeInTheDocument()
  })

  it('says when the plan is for Canvas Test, and names it on the Apply button', () => {
    render(<Harness plan={{ ...PLAN, instance: { key: 'test', label: 'Test', host: 'school.test.instructure.com' } }} />)
    expect(screen.getByRole('note')).toHaveTextContent('Canvas Test (school.test.instructure.com), not live.')
    expect(screen.getByRole('button', { name: 'Apply update on Test' })).toBeInTheDocument()
  })

  it('applies without the courses left out', async () => {
    const onApply = vi.fn()
    render(<Harness onApply={onApply} />)
    await userEvent.click(screen.getByRole('checkbox', { name: 'Change History (202610-HST-105-OL-A)' }))
    expect(screen.getByText(/1 course, 2 changes; 1 course left out\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Apply update' }))
    expect(onApply).toHaveBeenCalledWith([52])
  })

  it('can untick and tick every course; Apply needs one', async () => {
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Untick all' }))
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Tick all' }))
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeEnabled()
  })

  it('warns when the source course lacks an item', () => {
    render(<Harness plan={{ ...PLAN, source: { ...SOURCE, missing: ['Test out Classic'] } }} />)
    expect(screen.getByRole('status')).toHaveTextContent('has no “Test out Classic”, so it can’t be copied')
  })

  it('says so when nothing needs changing', () => {
    render(<Harness plan={{ ...PLAN, courses: [DONE] }} />)
    expect(screen.getByText('Every course with Respondus exams is already set up.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeDisabled()
  })
})

describe('OutcomeView', () => {
  const OUTCOME = {
    source: SOURCE,
    courses: [
      { course_id: 50, sis_course_id: 'BIO', course_name: 'Biology', url: '', ldb_url: 'https://canvas.test/ldb',
        steps: [{ label: 'Turn on the LockDown Browser tab', ok: true, error: null },
                { label: 'Copy the practice quiz', ok: false, error: '403 Forbidden' }],
        notes: ['Check in LockDown Browser (the course’s tab) that “Test out” requires LockDown Browser'] },
      { course_id: 52, sis_course_id: 'HST', course_name: 'History', url: '', ldb_url: 'https://canvas.test/x',
        steps: [{ label: 'Publish the module', ok: true, error: null }], notes: [] },
      { course_id: 53, sis_course_id: 'ENG', course_name: 'English', url: '', ldb_url: null,
        steps: [{ label: 'Publish the module', ok: true, error: null }], notes: [],
        review: ['“Practice” may already be one'] },
    ],
    stats: {},
  }

  it('says when the update was applied on Canvas Beta', () => {
    render(<OutcomeView outcome={{ ...OUTCOME, instance: { key: 'beta', label: 'Beta', host: 'b' } }} onReset={() => {}} />)
    expect(screen.getByRole('note')).toHaveTextContent('Canvas Beta (b), not live.')
  })

  it('shows each change’s result and what to check by hand', () => {
    render(<OutcomeView outcome={OUTCOME} onReset={() => {}} />)
    expect(screen.getByRole('heading', { name: 'Update applied: 3 courses' })).toBeInTheDocument()
    expect(screen.getByText(/2 courses need a look/)).toBeInTheDocument()
    expect(screen.getByText('“Practice” may already be one')).toBeInTheDocument()
    expect(screen.getByText('403 Forbidden')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Open LockDown Browser in this course' })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://canvas.test/ldb')
  })
})
