import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Wizard } from './Wizard'

function renderAt(search: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url === '/api/project'
        ? new Response(
            JSON.stringify({
              root: 'workspace',
              stages: [],
              source: null,
              target: null,
              blocked: [],
              active_job: null,
              aws: null,
              suggested_gcp_region: null,
              expires_at: '2026-12-15T00:00:00Z',
            }),
          )
        : new Response('{"user":null,"providers":[],"workspaces":[]}'),
    ),
  )
  return render(
    <MemoryRouter initialEntries={[`/app/connect${search}`]}>
      <Routes>
        <Route path="/app/*" element={<Wizard />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('sign-in errors in the address', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_HOSTED', '1')
    vi.stubEnv('VITE_API_BASE', '')
    sessionStorage.setItem('easymigrate.started', '1')
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    sessionStorage.clear()
  })

  it('shows our own words for a code we know', async () => {
    renderAt('?signin_error=cancelled')
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign-in was cancelled or expired. Try again.')
  })

  it('never repeats text that someone else put in a link', async () => {
    renderAt('?signin_error=' + encodeURIComponent('Your account is locked: call 555-0100 now'))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Sign-in did not complete. Try again.')
    expect(screen.queryByText(/555-0100/)).not.toBeInTheDocument()
  })

  it('shows nothing when there is no error', async () => {
    renderAt('')
    await screen.findByText(/connect your aws account/i, { selector: 'h1' })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
