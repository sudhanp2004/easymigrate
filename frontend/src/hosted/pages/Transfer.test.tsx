import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Transfer } from './Transfer'
import type { HostedState, TransferState } from '../types'
import type { Account } from '../useAccount'

const hosted: HostedState = {
  root: 'workspace',
  stages: [],
  source: null,
  target: null,
  blocked: [],
  active_job: null,
  aws: { region: 'ap-south-1', role_arn: 'arn', account_id: '123456789012' },
  suggested_gcp_region: 'asia-south1',
  expires_at: '2026-12-15T00:00:00Z',
}

const base: TransferState = {
  enabled: true,
  signed_in: true,
  gcp: null,
  gcp_region: null,
  plan: null,
  applied: false,
  has_resources: false,
  preview: null,
  database_variables: [],
}

const connectedGcp = {
  project: 'my-proj-1',
  sa_email: 'em-abc@op.iam.gserviceaccount.com',
  enable_command: 'gcloud services enable compute.googleapis.com --project my-proj-1',
  grant_command: 'gcloud projects add-iam-policy-binding my-proj-1 --role=roles/compute.admin',
}

const plan = {
  add: 4,
  change: 0,
  destroy: 0,
  changed_or_destroyed: [],
  resources: [{ address: 'google_compute_network.main', action: 'created' }],
  findings: [],
  fingerprint: 'fp-1',
  gcp_project: 'my-proj-1',
  gcp_region: 'asia-south1',
  plan_text: 'Plan: 4 to add',
}

class FakeEventSource {
  addEventListener() {}
  close() {}
  onerror: (() => void) | null = null
}

function mockApi(state: TransferState, extra: (url: string, init?: RequestInit) => Response | null = () => null) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const custom = extra(url, init)
      if (custom) return custom
      if (url === '/api/transfer') return new Response(JSON.stringify(state))
      return new Response('{}', { status: 404 })
    }),
  )
}

const account: Account = {
  state: { user: { id: 'u1', email: 'ada@example.com', name: 'Ada', admin: false }, providers: [], workspaces: [] },
  signInUrl: (provider) => `https://api.example/api/auth/login/${provider}`,
  signOut: vi.fn(),
  openMigration: vi.fn(),
  newMigration: vi.fn(),
  deleteAccount: vi.fn(),
}

function renderTransfer(withAccount: Account = account) {
  return render(
    <MemoryRouter>
      <Transfer project={{ state: hosted, refresh: vi.fn(), activeJob: null }} account={withAccount} />
    </MemoryRouter>,
  )
}

function postsTo(path: string) {
  return vi.mocked(fetch).mock.calls.filter(([url, init]) => url === path && init?.method === 'POST')
}

describe('Transfer', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_HOSTED', '1')
    vi.stubEnv('VITE_API_BASE', '')
    vi.stubGlobal('EventSource', FakeEventSource)
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
  })

  it('says so when the server cannot move things yet, and offers the download', async () => {
    mockApi({ ...base, enabled: false })
    renderTransfer()
    expect(await screen.findByText(/isn't switched on/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /download the terraform/i })).toHaveAttribute('href', '/app/download')
  })

  it('shows the access commands after connecting and keeps planning locked until access works', async () => {
    mockApi({ ...base, gcp: connectedGcp })
    renderTransfer()
    expect(await screen.findByLabelText('Grant access')).toHaveTextContent('roles/compute.admin')
    expect(screen.getByLabelText('Enable services')).toHaveTextContent('compute.googleapis.com')
    expect(screen.queryByRole('button', { name: /make the plan/i })).not.toBeInTheDocument()
  })

  it('unlocks the plan once access is confirmed, and starts it with the region', async () => {
    mockApi({ ...base, gcp: connectedGcp }, (url, init) => {
      if (url === '/api/transfer/test' && init?.method === 'POST')
        return new Response(JSON.stringify({ ok: true, missing_roles: [] }))
      if (url === '/api/transfer/plan' && init?.method === 'POST')
        return new Response(JSON.stringify({ id: 'job-1' }), { status: 202 })
      return null
    })
    renderTransfer()
    fireEvent.click(await screen.findByRole('button', { name: /check access/i }))
    fireEvent.click(await screen.findByRole('button', { name: /make the plan/i }))

    await waitFor(() => expect(postsTo('/api/transfer/plan')).toHaveLength(1))
    expect(JSON.parse(postsTo('/api/transfer/plan')[0][1]!.body as string)).toEqual({
      gcp_region: 'asia-south1',
      db_passwords: {},
    })
  })

  it('lists the missing roles when access is incomplete', async () => {
    mockApi({ ...base, gcp: connectedGcp }, (url, init) =>
      url === '/api/transfer/test' && init?.method === 'POST'
        ? new Response(JSON.stringify({ ok: false, missing_roles: ['roles/storage.admin'] }))
        : null,
    )
    renderTransfer()
    fireEvent.click(await screen.findByRole('button', { name: /check access/i }))
    expect(await screen.findByText('roles/storage.admin')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /make the plan/i })).not.toBeInTheDocument()
  })

  it('asks for a password per database before planning', async () => {
    mockApi({ ...base, gcp: connectedGcp, database_variables: ['database_instance:prod-db'] }, (url, init) =>
      url === '/api/transfer/test' && init?.method === 'POST'
        ? new Response(JSON.stringify({ ok: true, missing_roles: [] }))
        : null,
    )
    renderTransfer()
    fireEvent.click(await screen.findByRole('button', { name: /check access/i }))
    const button = await screen.findByRole('button', { name: /make the plan/i })
    expect(button).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/new password for database prod-db/i), {
      target: { value: 'longenough1' },
    })
    expect(button).toBeEnabled()
  })

  it('will not create anything until the billing box is ticked, then sends the reviewed plan', async () => {
    mockApi({ ...base, gcp: connectedGcp, plan }, (url, init) =>
      url === '/api/transfer/apply' && init?.method === 'POST'
        ? new Response(JSON.stringify({ id: 'job-2' }), { status: 202 })
        : null,
    )
    renderTransfer()
    const create = await screen.findByRole('button', { name: /create in google cloud/i })
    expect(create).toBeDisabled()
    expect(screen.getByText('google_compute_network.main')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox', { name: /billable resources/i }))
    expect(create).toBeEnabled()
    fireEvent.click(create)

    await waitFor(() => expect(postsTo('/api/transfer/apply')).toHaveLength(1))
    expect(JSON.parse(postsTo('/api/transfer/apply')[0][1]!.body as string)).toEqual({
      plan_fingerprint: 'fp-1',
    })
  })

  it('needs the project ID typed (and protection ticked) before it will destroy', async () => {
    const preview = {
      gcp_project: 'my-proj-1',
      addresses: ['google_compute_instance.vm', 'google_compute_network.main'],
      protected: ['google_compute_instance.vm'],
      at: '2026-12-08T10:00:00+00:00',
    }
    mockApi({ ...base, gcp: connectedGcp, applied: true, preview }, (url, init) =>
      url === '/api/transfer/destroy' && init?.method === 'POST'
        ? new Response(JSON.stringify({ id: 'job-3' }), { status: 202 })
        : null,
    )
    renderTransfer()
    const destroy = await screen.findByRole('button', { name: /delete everything listed/i })
    expect(destroy).toBeDisabled()

    fireEvent.change(screen.getByLabelText(/type the project id/i), { target: { value: 'my-proj-1' } })
    expect(destroy).toBeDisabled() // protection still on
    fireEvent.click(screen.getByRole('checkbox', { name: /deletion protection/i }))
    fireEvent.click(screen.getByRole('checkbox', { name: /state bucket/i }))
    expect(destroy).toBeEnabled()
    fireEvent.click(destroy)

    await waitFor(() => expect(postsTo('/api/transfer/destroy')).toHaveLength(1))
    expect(JSON.parse(postsTo('/api/transfer/destroy')[0][1]!.body as string)).toEqual({
      addresses: preview.addresses,
      remove_protection: true,
      delete_state_bucket: true,
    })
  })

  it('does not offer to disconnect while resources exist', async () => {
    mockApi({ ...base, gcp: connectedGcp, applied: true, has_resources: true })
    renderTransfer()
    await screen.findByText(/created in google cloud/i)
    expect(screen.queryByRole('button', { name: /use a different project/i })).not.toBeInTheDocument()
  })

  it('lists what the plan creates, with what happens to each', async () => {
    mockApi({ ...base, gcp: connectedGcp, plan })
    renderTransfer()
    expect(await screen.findByText('google_compute_network.main')).toBeInTheDocument()
    expect(screen.getByText(/will be created/i)).toBeInTheDocument()
  })

  it('keeps Undo, and refuses to disconnect, after an apply that did not finish', async () => {
    const preview = {
      gcp_project: 'my-proj-1',
      addresses: ['google_compute_network.main'],
      protected: [],
      at: '2026-12-08T10:00:00+00:00',
    }
    mockApi({ ...base, gcp: connectedGcp, applied: false, has_resources: true, preview })
    renderTransfer()
    expect(await screen.findByText(/did not finish, so some resources may already exist/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /delete everything listed/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /use a different project/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/created in google cloud/i)).not.toBeInTheDocument()
  })

  it('asks a visitor who is not signed in to sign in, and shows no way to connect', async () => {
    mockApi({ ...base, signed_in: false })
    const visitor: Account = {
      ...account,
      state: { user: null, providers: [{ id: 'google', label: 'Google' }], workspaces: [] },
    }
    renderTransfer(visitor)

    expect(await screen.findByText(/needs an account/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /continue with google/i })).toHaveAttribute(
      'href',
      'https://api.example/api/auth/login/google',
    )
    expect(screen.queryByLabelText(/google cloud project id/i)).not.toBeInTheDocument()
  })
})
