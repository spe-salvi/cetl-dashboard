import { render, screen, fireEvent } from '@testing-library/react'
import CatechismPage from './CatechismPage.jsx'
import { stubFetchWithTerms, jsonResponse } from '../../test/terms.js'

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('CatechismPage', () => {
  it('starts on Review and switches to Update, keeping the form', () => {
    render(<CatechismPage />)
    expect(screen.getByRole('tab', { name: 'Review' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Run review' })).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Main campus & online Exam 1 opens'), { target: { value: '2026-09-06' } })
    fireEvent.click(screen.getByRole('tab', { name: 'Update' }))
    expect(screen.getByRole('tab', { name: 'Update' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Prepare update' })).toBeInTheDocument()
    expect(screen.getByLabelText('THE-110')).toBeChecked()
    expect(screen.getByLabelText('Main campus & online Exam 1 opens')).toHaveValue('2026-09-06')
    expect(screen.getByText(/Prepare the update to see every change/)).toBeInTheDocument()
  })

  it('offers the Canvas instances the server lists', async () => {
    stubFetchWithTerms({
      other: url => Promise.resolve(jsonResponse(String(url).endsWith('/instances') ? [
        { key: 'live', label: 'Live', host: 'school.instructure.com', configured: true },
        { key: 'beta', label: 'Beta', host: 'school.beta.instructure.com', configured: true },
      ] : {})),
    })
    render(<CatechismPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Beta' }))
    expect(screen.getByRole('button', { name: 'Run review on Beta' })).toBeInTheDocument()
  })

})
