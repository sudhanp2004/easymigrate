import { SignInPrompt } from '../AccountMenu'
import type { Account } from '../useAccount'

function when(value: string): string {
  return new Date(value).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** Everything a signed-in visitor has started, with a way back into each. */
export function Migrations({ account }: { account: Account }) {
  const state = account.state
  if (!state) return <p>Loading…</p>
  if (!state.user) {
    return (
      <section className="h-page">
        <h1>My migrations</h1>
        <SignInPrompt account={account} reason="Sign in to see and continue your migrations." />
      </section>
    )
  }

  return (
    <section className="h-page">
      <h1>My migrations</h1>
      <p className="h-lead">
        Each migration is one AWS account and region on its way to Google Cloud. They are kept for 30
        days after you last open them.
      </p>
      <button type="button" className="h-button" onClick={() => void account.newMigration()}>
        Start a new migration
      </button>

      {state.workspaces.length === 0 ? (
        <div className="h-card">
          <p>You have no migrations yet.</p>
        </div>
      ) : (
        <ul className="h-migrations">
          {state.workspaces.map((migration) => (
            <li key={migration.id} className="h-card">
              <div>
                <strong>
                  {migration.aws_account_id ? `AWS ${migration.aws_account_id}` : 'AWS not connected yet'}
                </strong>
                {migration.region && <span className="h-subject"> · {migration.region}</span>}
                {migration.gcp_project && <span className="h-subject"> → {migration.gcp_project}</span>}
                {migration.current && <span className="h-tag">open now</span>}
                <p className="h-hint">Last opened {when(migration.last_active_at)}</p>
              </div>
              <button
                type="button"
                className="h-button h-button-ghost"
                onClick={() => void account.openMigration(migration.id)}
              >
                {migration.current ? 'Continue' : 'Open'}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
