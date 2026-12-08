import { Link } from 'react-router-dom'
import type { Account } from './useAccount'

/** "Sign in" for a visitor, or the account menu for someone signed in. Renders nothing when
 * the server has no sign-in provider switched on. */
export function AccountMenu({ account }: { account: Account }) {
  const state = account.state
  if (!state) return null

  if (!state.user) {
    if (state.providers.length === 0) return null
    return (
      <details className="h-menu">
        <summary className="h-menu-button">Sign in</summary>
        <div className="h-menu-list" role="menu">
          {state.providers.map((provider) => (
            <a key={provider.id} role="menuitem" href={account.signInUrl(provider.id)}>
              Continue with {provider.label}
            </a>
          ))}
        </div>
      </details>
    )
  }

  const label = state.user.name ?? state.user.email
  return (
    <details className="h-menu">
      <summary className="h-menu-button" aria-label={`Account: ${state.user.email}`}>
        <span className="h-avatar" aria-hidden="true">
          {label.slice(0, 1).toUpperCase()}
        </span>
        {label}
      </summary>
      <div className="h-menu-list" role="menu">
        <span className="h-menu-note">{state.user.email}</span>
        <Link role="menuitem" to="/app/migrations">
          My migrations
        </Link>
        <button type="button" role="menuitem" onClick={() => void account.signOut()}>
          Sign out
        </button>
        <button
          type="button"
          role="menuitem"
          className="h-menu-danger"
          onClick={() => void account.deleteAccount()}
        >
          Delete my account
        </button>
      </div>
    </details>
  )
}

/** Sign-in buttons inline in a page, for the moments an account is needed. */
export function SignInPrompt({ account, reason }: { account: Account; reason: string }) {
  const providers = account.state?.providers ?? []
  return (
    <div className="h-card">
      <h2>Sign in to continue</h2>
      <p>{reason}</p>
      {providers.length === 0 ? (
        <p className="h-hint">Signing in isn't switched on for this server yet.</p>
      ) : (
        <div className="h-hero-actions">
          {providers.map((provider) => (
            <a key={provider.id} className="h-button" href={account.signInUrl(provider.id)}>
              Continue with {provider.label}
            </a>
          ))}
        </div>
      )}
      <p className="h-hint">
        Your work so far comes with you. Signing in also keeps your migrations for 30 days instead of 7.
      </p>
    </div>
  )
}
