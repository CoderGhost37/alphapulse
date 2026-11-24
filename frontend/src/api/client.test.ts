import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, setPortfolioLockedHandler, setUnauthorizedHandler } from './client'

function answer(status: number) {
  vi.stubGlobal('fetch', () => Promise.resolve(new Response(JSON.stringify({ detail: 'Refused.' }), { status })))
}

afterEach(() => {
  setUnauthorizedHandler(null)
  setPortfolioLockedHandler(null)
})

describe('the api client', () => {
  it('tells the shell when the api says the portfolio is locked', async () => {
    const locked = vi.fn()
    const unauthorized = vi.fn()
    setPortfolioLockedHandler(locked)
    setUnauthorizedHandler(unauthorized)
    answer(423)

    const { response } = await api.GET('/api/holdings')

    expect(response.status).toBe(423)
    expect(locked).toHaveBeenCalledOnce()
    expect(unauthorized).not.toHaveBeenCalled()
  })

  it('sends a logged-out browser to log in from every route but the login itself', async () => {
    const unauthorized = vi.fn()
    setUnauthorizedHandler(unauthorized)
    answer(401)

    await api.POST('/api/auth/login', { body: { password: 'a-guess' } })
    expect(unauthorized).not.toHaveBeenCalled()

    await api.POST('/api/auth/portfolio/unlock', { body: { password: 'a-guess' } })
    await api.GET('/api/holdings')
    expect(unauthorized).toHaveBeenCalledTimes(2)
  })
})
