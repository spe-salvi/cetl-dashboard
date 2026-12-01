import { render, screen } from '@testing-library/react'

describe('test setup', () => {
  it('renders React into jsdom with jest-dom matchers', () => {
    render(<p>hello</p>)
    expect(screen.getByText('hello')).toBeInTheDocument()
  })
})
