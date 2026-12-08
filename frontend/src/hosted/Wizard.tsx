import { type ReactNode, useEffect, useState } from 'react'
import {
  Link,
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router-dom'
import { ApiError } from '../api/client'
import { Brand } from '../app/Brand'
import { AccountMenu } from './AccountMenu'
import { ThemeToggle } from './ThemeToggle'
import {
  HOSTED_STEPS,
  STEP_LABELS,
  type HostedPage,
  firstIncompleteStep,
  stepComplete,
  stepProblems,
} from './hostedGating'
import { Connect } from './pages/Connect'
import { Decisions } from './pages/Decisions'
import { Download } from './pages/Download'
import { Finish } from './pages/Finish'
import { HostedScan } from './pages/HostedScan'
import { Report } from './pages/Report'
import { Migrations } from './pages/Migrations'
import { Review } from './pages/Review'
import { Transfer } from './pages/Transfer'
import type { HostedPageProps, HostedState } from './types'
import { type Account, useAccount } from './useAccount'
import { type HostedProject, useHostedProject } from './useHostedProject'

/** What the sign-in page is sent back with, in words. Anything else (including text put in a
 * link by someone else) gets the generic line: the page never repeats what the address says. */
const SIGN_IN_ERRORS: Record<string, string> = {
  cancelled: 'Sign-in was cancelled or expired. Try again.',
  unverified: "That account has no verified email address, so it can't be used to sign in.",
  provider: 'Could not complete sign-in with the provider. Try again.',
}
const SIGN_IN_ERROR_GENERIC = 'Sign-in did not complete. Try again.'

function Shell({
  project,
  account,
  children,
}: {
  project?: HostedProject
  account: Account
  children: ReactNode
}) {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const [signInError] = useState(() => {
    const code = params.get('signin_error')
    return code === null ? null : (SIGN_IN_ERRORS[code] ?? SIGN_IN_ERROR_GENERIC)
  })
  useEffect(() => {
    // Show it once, then take it out of the address bar.
    if (params.has('signin_error')) {
      const next = new URLSearchParams(params)
      next.delete('signin_error')
      setParams(next, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function deleteData() {
    if (!project) return
    if (!window.confirm('Delete everything EasyMigrate holds for this session? This cannot be undone.'))
      return
    try {
      await project.remove()
    } catch (err) {
      // 409: resources may still exist in the visitor's Google Cloud project.
      const detail = err instanceof ApiError ? err.detail : 'Could not delete your data.'
      if (!(err instanceof ApiError && err.status === 409)) {
        window.alert(detail)
        return
      }
      if (!window.confirm(`${detail}\n\nDelete your data here anyway?`)) return
      await project.remove(true)
    }
    navigate('/')
  }

  return (
    <div className="h-app">
      <header className="h-app-header">
        <Link to="/" className="h-brand-link" aria-label="EasyMigrate home">
          <Brand />
        </Link>
        <nav className="h-app-links">
          <Link to="/guide" target="_blank" rel="noopener">
            Guide
          </Link>
          {project?.state && (
            <button type="button" className="h-link-button" onClick={deleteData}>
              Delete my data
            </button>
          )}
          <ThemeToggle />
          <AccountMenu account={account} />
        </nav>
      </header>
      {signInError && (
        <p className="error h-notice" role="alert">
          {signInError}
        </p>
      )}
      {children}
    </div>
  )
}

function Progress({ state }: { state: HostedState }) {
  const { pathname } = useLocation()
  const inFinish = /^\/app\/(finish|download|transfer)/.test(pathname)
  return (
    <ol className="h-progress">
      {HOSTED_STEPS.map((step, index) => (
        <li key={step} className={stepComplete(step, state) ? 'done' : ''}>
          <NavLink
            to={`/app/${step}`}
            className={({ isActive }) => (isActive || (step === 'finish' && inFinish) ? 'current' : '')}
          >
            <span className="h-step-number">{stepComplete(step, state) ? '✓' : index + 1}</span>
            {STEP_LABELS[step]}
          </NavLink>
        </li>
      ))}
    </ol>
  )
}

function Gate({ step, state, children }: { step: HostedPage; state: HostedState; children: ReactNode }) {
  const problems = stepProblems(step, state)
  if (problems.length === 0) return <>{children}</>
  const next = firstIncompleteStep(state)
  return (
    <section className="h-card">
      <h2>Not ready yet</h2>
      <ul>
        {problems.map((problem) => (
          <li key={problem}>{problem}</li>
        ))}
      </ul>
      <Link className="h-button" to={`/app/${next}`}>
        Go to {STEP_LABELS[next]}
      </Link>
    </section>
  )
}

export function Wizard() {
  const project = useHostedProject()
  const account = useAccount()

  if (project.sessionEnded) {
    return (
      <Shell account={account}>
        <section className="h-card">
          <h1>Your session has ended</h1>
          <p>
            EasyMigrate deletes everything 7 days after your last visit, or when you delete it
            yourself. If you had signed in, sign in again (top right) to get your work back.
            Otherwise start again to make a new report. If you created an AWS role for the old
            session, delete its <code>EasyMigrateReadOnly-…</code> stack in CloudFormation.
          </p>
          <button type="button" className="h-button" onClick={() => void project.restart()}>
            Start again
          </button>
        </section>
      </Shell>
    )
  }

  const state = project.state
  if (!state) {
    return (
      <Shell account={account}>
        <section className="h-card h-loading">
          {project.error ? (
            <p className="error">{project.error}</p>
          ) : project.waking ? (
            <p>Waking the server up. The free server sleeps when nobody uses it, so this can take up to a minute…</p>
          ) : (
            <p>Loading…</p>
          )}
        </section>
      </Shell>
    )
  }

  const props: HostedPageProps = { project }
  const page = (step: HostedPage, element: ReactNode) => (
    <Gate step={step} state={state}>
      {element}
    </Gate>
  )

  return (
    <Shell project={project} account={account}>
      <Progress state={state} />
      <main className="h-main">
        <Routes>
          <Route index element={<Navigate to={firstIncompleteStep(state)} replace />} />
          <Route path="connect" element={<Connect {...props} />} />
          <Route path="scan" element={page('scan', <HostedScan {...props} />)} />
          <Route path="review" element={page('review', <Review {...props} />)} />
          <Route path="decisions" element={page('decisions', <Decisions {...props} />)} />
          <Route path="migrations" element={<Migrations account={account} />} />
          <Route path="finish" element={page('finish', <Finish account={account} />)} />
          <Route path="download" element={page('download', <Download {...props} />)} />
          <Route
            path="transfer"
            element={page('transfer', <Transfer {...props} account={account} />)}
          />
          <Route path="report" element={page('decisions', <Report />)} />
          <Route path="*" element={<Navigate to="/app" replace />} />
        </Routes>
      </main>
    </Shell>
  )
}
