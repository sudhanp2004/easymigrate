import { Link } from 'react-router-dom'
import type { Account } from '../useAccount'

/** The fork that keeps "just checking" apart from "really shifting". Nothing on the download
 * path touches Google Cloud; only the transfer path does, and only after the visitor opts in. */
export function Finish({ account }: { account: Account }) {
  const signedIn = Boolean(account.state?.user)
  const providers = account.state?.providers ?? []
  return (
    <section className="h-page">
      <h1>How do you want to finish?</h1>
      <p className="h-lead">
        You've reviewed what moves and decided how each difference is handled. Pick one. You can come
        back and do the other later.
      </p>

      <div className="h-grid h-grid-2">
        <div className="h-tile">
          <h3>Just take it with me</h3>
          <p>
            Download the Google Cloud setup as Terraform code plus the full report. Nothing is created
            anywhere, and EasyMigrate never touches Google Cloud. You run it yourself when you're ready.
          </p>
          <p className="h-hint">Best if you're checking, comparing, or want your team to review first.</p>
          <Link className="h-button h-button-ghost" to="/app/download">
            Download
          </Link>
        </div>
        <div className="h-tile h-tile-accent">
          <h3>Move it for me</h3>
          <p>
            EasyMigrate creates the resources in <strong>your</strong> Google Cloud project: you give
            it access with a few copy-and-paste commands, review the plan, and approve. It can undo
            everything it created with one button.
          </p>
          <p className="h-hint">
            This creates real, billable resources in your Google Cloud account. Configuration only: no
            data is copied.
          </p>
          {signedIn || providers.length === 0 ? (
            <Link className="h-button" to="/app/transfer">
              Move it to Google Cloud
            </Link>
          ) : (
            <>
              <p className="h-hint">
                Moving things needs an account, so there is always a person behind every change. Sign in and
                your work comes with you.
              </p>
              <div className="h-hero-actions">
                {providers.map((provider) => (
                  <a key={provider.id} className="h-button" href={account.signInUrl(provider.id)}>
                    Sign in with {provider.label} to move it
                  </a>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  )
}
