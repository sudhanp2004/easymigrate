import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AccountMenu } from './AccountMenu'
import { Finish } from './pages/Finish'
import { Migrations } from './pages/Migrations'
import type { Account, AccountState } from './useAccount'

function accountWith(state: AccountState | null): Account {
  return {
    state,
    signInUrl: (provider) => `https://api.example/api/auth/login/${provider}`,
    signOut: vi.fn(),
    openMigration: vi.fn(),
    newMigration: vi.fn(),
    deleteAccount: vi.fn(),
  }
}

const providers = [
  { id: 'google', label: 'Google' },
  { id: 'github', label: 'GitHub' },
]
const user = { id: 'u1', email: 'ada@example.com', name: 'Ada', admin: false }

const migration = {
  id: 'w1'.padEnd(32, '0'),
  ws8: 'w1000000',
  created_at: '2026-12-01T10:00:00Z',
  last_active_at: '2026-12-05T10:00:00Z',
  aws_account_id: '123456789012',
  region: 'ap-south-1',
  gcp_project: null,
  current: false,
}

afterEach(cleanup)

describe('AccountMenu', () => {
  it('offers every configured provider to a visitor', () => {
    render(
      <MemoryRouter>
        <AccountMenu account={accountWith({ user: null, providers, workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('menuitem', { name: /continue with google/i })).toHaveAttribute(
      'href',
      'https://api.example/api/auth/login/google',
    )
    expect(screen.getByRole('menuitem', { name: /continue with github/i })).toBeInTheDocument()
  })

  it('shows nothing when the server has no sign-in switched on', () => {
    const { container } = render(
      <MemoryRouter>
        <AccountMenu account={accountWith({ user: null, providers: [], workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('shows who is signed in with a way to their migrations and to sign out', () => {
    render(
      <MemoryRouter>
        <AccountMenu account={accountWith({ user, providers, workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /my migrations/i })).toHaveAttribute('href', '/app/migrations')
    expect(screen.getByRole('menuitem', { name: /sign out/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /delete my account/i })).toBeInTheDocument()
  })
})

describe('Finish', () => {
  it('lets anyone download, whether or not they are signed in', () => {
    render(
      <MemoryRouter>
        <Finish account={accountWith({ user: null, providers, workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: /download/i })).toHaveAttribute('href', '/app/download')
  })

  it('asks a visitor to sign in before moving things, and keeps their work', () => {
    render(
      <MemoryRouter>
        <Finish account={accountWith({ user: null, providers, workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('link', { name: /move it to google cloud/i })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /sign in with google to move it/i })).toBeInTheDocument()
    expect(screen.getByText(/your work comes with you/i)).toBeInTheDocument()
  })

  it('goes straight to moving it for someone signed in', () => {
    render(
      <MemoryRouter>
        <Finish account={accountWith({ user, providers, workspaces: [] })} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: /move it to google cloud/i })).toHaveAttribute(
      'href',
      '/app/transfer',
    )
  })
})

describe('Migrations', () => {
  it('asks to sign in when nobody is', () => {
    render(<Migrations account={accountWith({ user: null, providers, workspaces: [] })} />)
    expect(screen.getByText(/sign in to see and continue your migrations/i)).toBeInTheDocument()
  })

  it('lists each migration with a way back in', () => {
    const open = vi.fn()
    const account = { ...accountWith({ user, providers, workspaces: [migration, { ...migration, id: 'w2'.padEnd(32, '0'), current: true }] }), openMigration: open }
    render(<Migrations account={account} />)

    expect(screen.getAllByText(/AWS 123456789012/)).toHaveLength(2)
    expect(screen.getByText('open now')).toBeInTheDocument()
    screen.getByRole('button', { name: 'Open' }).click()
    expect(open).toHaveBeenCalledWith('w1'.padEnd(32, '0'))
    expect(screen.getByRole('button', { name: /start a new migration/i })).toBeInTheDocument()
  })

  it('says so when there is nothing yet', () => {
    render(<Migrations account={accountWith({ user, providers, workspaces: [] })} />)
    expect(screen.getByText(/no migrations yet/i)).toBeInTheDocument()
  })
})
