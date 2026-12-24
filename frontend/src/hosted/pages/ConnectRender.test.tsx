import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { stepComplete } from '../hostedGating'
import type { HostedState } from '../types'
import { Connect } from './Connect'

const scanned = {
  source: { cloud: 'render', account_id: 'tea-1', region: 'oregon' },
  aws: null,
  stages: [],
  blocked: [],
} as unknown as HostedState

describe('Connecting Render', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_HOSTED', '1')
    vi.stubEnv('VITE_API_BASE', '')
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
  })

  function open(answer: Response, state: HostedState | null = null) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => (url === '/api/render/scan' ? answer : new Response('{}', { status: 404 }))),
    )
    render(
      <MemoryRouter>
        <Connect project={{ state, refresh: vi.fn(), activeJob: null }} />
      </MemoryRouter>,
    )
    if (!state) fireEvent.click(screen.getByRole('button', { name: 'Render' }))
  }

  it('sends the key once and shows why it was refused', async () => {
    open(new Response(JSON.stringify({ detail: 'Render did not accept that API key.' }), { status: 400 }))
    const field = screen.getByLabelText(/render api key/i)
    expect(field).toHaveAttribute('type', 'password')
    fireEvent.change(field, { target: { value: ' rnd_abc ' } })
    fireEvent.click(screen.getByRole('button', { name: /scan render/i }))

    expect(await screen.findByText(/did not accept/i)).toBeInTheDocument()
    const post = vi.mocked(fetch).mock.calls.find(([url]) => url === '/api/render/scan')!
    expect(JSON.parse(post[1]!.body as string)).toEqual({ api_key: 'rnd_abc', workspace: '' })
  })

  it('forgets the key as soon as the scan has started', async () => {
    vi.stubGlobal('EventSource', class { addEventListener() {} close() {} })
    open(new Response(JSON.stringify({ id: 'j1', stage: 'scan', status: 'running' }), { status: 202 }))
    fireEvent.change(screen.getByLabelText(/render api key/i), { target: { value: 'rnd_abc' } })
    fireEvent.click(screen.getByRole('button', { name: /scan render/i }))
    await waitFor(() => expect(screen.getByLabelText(/render api key/i)).toHaveValue(''))
  })

  it('opens on Render after a Render scan, and counts as connected', () => {
    open(new Response('{}'), scanned)
    expect(screen.getByRole('link', { name: /review what was found/i })).toBeInTheDocument()
    expect(stepComplete('connect', scanned)).toBe(true)
  })
})
