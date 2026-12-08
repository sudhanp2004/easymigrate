import { useCallback, useEffect, useState } from 'react'
import { ApiError, api } from '../api/client'
import { apiBase } from './config'
import { STARTED_KEY } from './useHostedProject'

export interface Provider {
  id: string
  label: string
}

export interface Migration {
  id: string
  ws8: string
  created_at: string
  last_active_at: string
  aws_account_id: string | null
  region: string | null
  gcp_project: string | null
  current: boolean
}

export interface AccountUser {
  id: string
  email: string
  name: string | null
  admin: boolean
}

export interface AccountState {
  user: AccountUser | null
  providers: Provider[]
  workspaces: Migration[]
}

export interface Account {
  state: AccountState | null
  /** The address that starts signing in with `provider` (a normal page navigation). */
  signInUrl: (provider: string) => string
  signOut: () => Promise<void>
  openMigration: (id: string) => Promise<void>
  newMigration: () => Promise<void>
  deleteAccount: () => Promise<void>
}

function forgetLocalSession(): void {
  try {
    sessionStorage.removeItem(STARTED_KEY)
  } catch {
    // storage blocked: nothing to forget
  }
}

/** Who is signed in, and what they can do about it. Anonymous visitors get `user: null`. */
export function useAccount(): Account {
  const [state, setState] = useState<AccountState | null>(null)

  const load = useCallback(() => {
    api<Partial<AccountState>>('/api/me')
      .then((body) =>
        setState({
          user: body.user ?? null,
          providers: body.providers ?? [],
          workspaces: body.workspaces ?? [],
        }),
      )
      .catch(() => setState({ user: null, providers: [], workspaces: [] }))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const signOut = useCallback(async () => {
    await api('/api/auth/logout', { method: 'POST' })
    forgetLocalSession()
    window.location.assign('/')
  }, [])

  const openMigration = useCallback(async (id: string) => {
    await api(`/api/me/workspaces/${encodeURIComponent(id)}/open`, { method: 'POST' })
    window.location.assign('/app')
  }, [])

  const newMigration = useCallback(async () => {
    await api('/api/workspaces', { method: 'POST' })
    window.location.assign('/app/connect')
  }, [])

  const deleteAccount = useCallback(async () => {
    try {
      await api('/api/me', { method: 'DELETE' })
    } catch (err) {
      // 409: resources may still exist in the visitor's Google Cloud project.
      if (!(err instanceof ApiError && err.status === 409)) throw err
      if (!window.confirm(`${err.detail}\n\nDelete your account anyway?`)) return
      await api('/api/me?force=true', { method: 'DELETE' })
    }
    forgetLocalSession()
    window.location.assign('/')
  }, [])

  return {
    state,
    signInUrl: (provider) => `${apiBase()}/api/auth/login/${encodeURIComponent(provider)}`,
    signOut,
    openMigration,
    newMigration,
    deleteAccount,
  }
}
