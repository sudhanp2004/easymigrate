import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../../api/client'
import type { JobRecord } from '../../api/types'
import { useJobStream } from '../../api/useJobStream'
import type { HostedPageProps, TransferState } from '../types'

const LOG_LINES = 300

function CopyBlock({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // clipboard blocked: the text is selectable in the box
    }
  }
  return (
    <div className="h-copy">
      <pre className="h-code" aria-label={label}>
        {text}
      </pre>
      <button type="button" className="h-button h-button-small h-button-ghost" onClick={copy}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  )
}

function JobLog({ lines, status }: { lines: string[]; status: string | null }) {
  return (
    <div className="h-job">
      {status === null ? (
        <p className="h-working">
          <span className="h-spinner" aria-hidden="true" /> Working… this can take several minutes. You can
          leave this page open.
        </p>
      ) : status === 'succeeded' ? (
        <p className="h-ok">Finished.</p>
      ) : (
        <p className="error">It stopped with an error: see the box at the top of the page.</p>
      )}
      {lines.length > 0 && <pre className="h-log">{lines.slice(-LOG_LINES).join('\n')}</pre>}
    </div>
  )
}

export function Transfer({ project }: HostedPageProps) {
  const [t, setT] = useState<TransferState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [jobId, setJobId] = useState<string | null>(project.activeJob?.id ?? null)
  const [jobStage, setJobStage] = useState<string | null>(project.activeJob?.stage ?? null)
  const { lines, status, error: jobError } = useJobStream(jobId)

  const [gcpProject, setGcpProject] = useState('')
  const [accessOk, setAccessOk] = useState(false)
  const [missing, setMissing] = useState<string[]>([])
  const [region, setRegion] = useState('')
  const [passwords, setPasswords] = useState<Record<string, string>>({})
  const [ack, setAck] = useState(false)
  const [liftProtection, setLiftProtection] = useState(false)
  const [deleteBucket, setDeleteBucket] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api<TransferState>('/api/transfer')
      .then(setT)
      .catch((err) => setError(err instanceof ApiError ? err.detail : 'Could not load the transfer.'))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if (status) {
      load()
      project.refresh()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status])

  const running = jobId !== null && status === null

  async function call<T>(path: string, body?: unknown): Promise<T | null> {
    setError(null)
    setBusy(true)
    try {
      return await api<T>(path, {
        method: 'POST',
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      })
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'That did not work.')
      return null
    } finally {
      setBusy(false)
    }
  }

  async function startJob(path: string, stage: string, body?: unknown) {
    const job = await call<JobRecord>(path, body)
    if (job) {
      setJobId(job.id)
      setJobStage(stage)
    }
  }

  async function connect(event: React.FormEvent) {
    event.preventDefault()
    const next = await call<TransferState>('/api/transfer/connect', { gcp_project: gcpProject.trim() })
    if (next) {
      setT(next)
      setAccessOk(false)
    }
  }

  async function testAccess() {
    const result = await call<{ ok: boolean; missing_roles: string[] }>('/api/transfer/test')
    if (result) {
      setAccessOk(result.ok)
      setMissing(result.missing_roles)
    }
  }

  async function disconnect() {
    const next = await call<TransferState>('/api/transfer/disconnect')
    if (next) {
      setT(next)
      setAccessOk(false)
    }
  }

  if (!t) {
    return (
      <section className="h-page">
        <h1>Move it to Google Cloud</h1>
        {error ? <p className="error">{error}</p> : <p>Loading…</p>}
      </section>
    )
  }

  if (!t.enabled) {
    return (
      <section className="h-page">
        <h1>Move it to Google Cloud</h1>
        <div className="h-card">
          <p>
            {t.source === 'render'
              ? "Services from Render need their images built first, so EasyMigrate can't create them for you yet. The download has the Terraform and the exact commands."
              : "Moving things for you isn't switched on for this server yet."}
          </p>
          <Link className="h-button" to="/app/download">
            Download the Terraform instead
          </Link>
        </div>
      </section>
    )
  }

  const connected = t.gcp !== null
  const plan = t.plan
  const defaultRegion = t.gcp_region ?? project.state?.suggested_gcp_region ?? ''
  const regionValue = region || defaultRegion
  const needsPasswords = t.database_variables.length > 0
  const passwordsFilled = t.database_variables.every((id) => (passwords[id] ?? '').length >= 8)
  const showLog = jobId !== null
  const preview = t.preview
  const confirmedDestroy = preview !== null && typed.trim() === preview.gcp_project

  return (
    <section className="h-page">
      <h1>Move it to Google Cloud</h1>
      <p className="h-lead">
        EasyMigrate will create your infrastructure in your own Google Cloud project, in four steps.
        Nothing is created until you press <strong>Create</strong> in step 3, and you can undo it all in
        step 4.
      </p>
      {!t.signed_in && connected && (
        <p className="h-hint">
          You are not signed in, so the <strong>Delete</strong> button works only from this browser, and
          your session is kept 7 days after your last visit. Keep this browser's data until you have
          tried it out, or sign in (top right) to keep it 30 days and open it from anywhere.
        </p>
      )}
      {error && <p className="error">{error}</p>}
      {status === 'failed' && jobError && (
        <div className="h-card h-danger" role="alert">
          <h2>That step did not finish</h2>
          <p className="h-wrap">{jobError}</p>
        </div>
      )}

      {/* 1 --------------------------------------------------------------------------------- */}
      <div className="h-card">
        <h2>
          <span className="h-num">1</span> Give EasyMigrate access to your Google Cloud project
        </h2>
        {!connected ? (
          <form onSubmit={connect}>
            <label className="h-field">
              Google Cloud project ID
              <input
                value={gcpProject}
                onChange={(e) => setGcpProject(e.target.value)}
                placeholder="my-project-123456"
                spellCheck={false}
                required
              />
            </label>
            <p className="h-hint">
              The ID, not the display name: find it at the top of the Google Cloud console. The project
              needs billing turned on.
            </p>
            <button type="submit" className="h-button" disabled={busy}>
              Continue
            </button>
          </form>
        ) : (
          <>
            <p>
              Project <strong>{t.gcp?.project}</strong>. EasyMigrate made a private access account for this
              session: <code>{t.gcp?.sa_email}</code>. It can only be used from your session, and only on
              projects you grant it to.
            </p>
            <p>
              Open <a href="https://shell.cloud.google.com/" target="_blank" rel="noopener noreferrer">Google Cloud Shell ↗</a>{' '}
              (a terminal in your browser), make sure it's using the right project, and run these two
              things. The first turns on the Google Cloud services EasyMigrate uses; the second lets the
              access account manage them.
            </p>
            <CopyBlock label="Enable services" text={t.gcp?.enable_command ?? ''} />
            <CopyBlock label="Grant access" text={t.gcp?.grant_command ?? ''} />
            <p className="h-hint">
              You can remove the access at any time (IAM → find the account → remove), and it ends when
              you delete your data here.
            </p>
            <button type="button" className="h-button" disabled={busy || running} onClick={testAccess}>
              Check access
            </button>
            {!t.has_resources && (
              <button type="button" className="h-link-button h-spaced" onClick={disconnect}>
                Use a different project
              </button>
            )}
            {accessOk && <p className="h-ok">Access works. Go on to step 2.</p>}
            {missing.length > 0 && (
              <div className="error">
                <p>Not granted yet:</p>
                <ul>
                  {missing.map((role) => (
                    <li key={role}>
                      <code>{role}</code>
                    </li>
                  ))}
                </ul>
                <p>Run the second command again, wait a minute, and check again.</p>
              </div>
            )}
          </>
        )}
      </div>

      {/* 2 --------------------------------------------------------------------------------- */}
      {connected && (accessOk || plan || t.applied) && !t.applied && (
        <div className="h-card">
          <h2>
            <span className="h-num">2</span> Make the plan
          </h2>
          <p>
            The plan lists exactly what would be created. Making it changes nothing in your project,
            except creating a small storage bucket that keeps EasyMigrate's own record of what it built.
          </p>
          <label className="h-field">
            Google Cloud region
            <input
              value={regionValue}
              onChange={(e) => setRegion(e.target.value)}
              placeholder="e.g. asia-south1"
              spellCheck={false}
            />
          </label>
          {needsPasswords && (
            <>
              <p className="h-hint">
                AWS never reveals database passwords, so choose a new one for each migrated database (at
                least 8 characters). It is used once, to create the database, and is not shown again.
              </p>
              {t.database_variables.map((id) => (
                <label key={id} className="h-field">
                  New password for database {id.split(':').pop()}
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={passwords[id] ?? ''}
                    onChange={(e) => setPasswords({ ...passwords, [id]: e.target.value })}
                  />
                </label>
              ))}
            </>
          )}
          <button
            type="button"
            className="h-button"
            disabled={busy || running || !regionValue || (needsPasswords && !passwordsFilled)}
            onClick={() =>
              startJob('/api/transfer/plan', 'plan', {
                gcp_region: regionValue,
                db_passwords: passwords,
              })
            }
          >
            {plan ? 'Make the plan again' : 'Make the plan'}
          </button>
          {showLog && jobStage === 'plan' && <JobLog lines={lines} status={status} />}
        </div>
      )}

      {/* 3 --------------------------------------------------------------------------------- */}
      {plan && !t.applied && (
        <div className="h-card">
          <h2>
            <span className="h-num">3</span> Review and create
          </h2>
          <p>
            This will create <strong>{plan.add}</strong> resource{plan.add === 1 ? '' : 's'} in{' '}
            <strong>{plan.gcp_project}</strong> ({plan.gcp_region})
            {plan.change > 0 && `, change ${plan.change}`}
            {plan.destroy > 0 && `, and delete ${plan.destroy}`}.
          </p>
          <details className="h-details" open>
            <summary>Resources</summary>
            <ul className="h-findings">
              {plan.resources.map(({ address, action }) => (
                <li key={address}>
                  <code>{address}</code> <span className="h-subject">will be {action}</span>
                </li>
              ))}
            </ul>
          </details>
          {plan.findings.length > 0 && (
            <details className="h-details">
              <summary>Notes from the plan ({plan.findings.length})</summary>
              <ul className="h-findings">
                {plan.findings.map((f) => (
                  <li key={`${f.code}-${f.subject ?? ''}`}>{f.message}</li>
                ))}
              </ul>
            </details>
          )}
          <details className="h-details">
            <summary>Full plan output</summary>
            <pre className="h-log">{plan.plan_text}</pre>
          </details>
          <label className="h-check">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
            <span>
              I understand this creates billable resources in Google Cloud project{' '}
              <strong>{plan.gcp_project}</strong>, and that I pay Google for them.
            </span>
          </label>
          <button
            type="button"
            className="h-button"
            disabled={busy || running || !ack || !plan.fingerprint}
            onClick={() =>
              startJob('/api/transfer/apply', 'apply', { plan_fingerprint: plan.fingerprint })
            }
          >
            Create in Google Cloud
          </button>
          {showLog && jobStage === 'apply' && <JobLog lines={lines} status={status} />}
          <p className="h-hint">
            If this is interrupted (the server restarts, or a step fails), make the plan again and create
            again; it picks up where it stopped. If it says something already exists, delete that one
            resource in the Google Cloud console first.
          </p>
        </div>
      )}

      {/* 4 --------------------------------------------------------------------------------- */}
      {(t.applied || t.has_resources) && (
        <>
          {t.applied && (
          <div className="h-card h-success">
            <h2>
              <span className="h-num">✓</span> Created in Google Cloud
            </h2>
            <p>
              Your infrastructure is in project <strong>{t.gcp?.project}</strong>. Open the{' '}
              <a
                href={`https://console.cloud.google.com/home/dashboard?project=${encodeURIComponent(t.gcp?.project ?? '')}`}
                target="_blank"
                rel="noopener noreferrer"
              >
                Google Cloud console ↗
              </a>{' '}
              to see it. Data was not copied: databases start empty, disks start blank.
            </p>
            <p>
              <Link to="/app/report">Read the report</Link> for everything that needs attention next.
            </p>
          </div>
          )}
          {!t.applied && (
            <div className="h-card">
              <p>
                The last attempt to create things did not finish, so some resources may already exist in{' '}
                <strong>{t.gcp?.project}</strong>. You can make the plan again above, or undo what was
                created below.
              </p>
            </div>
          )}

          <div className="h-card h-danger">
            <h2>
              <span className="h-num">4</span> Undo: delete what EasyMigrate created
            </h2>
            <p>
              This deletes only what EasyMigrate created in this project, nothing else, and nothing in
              AWS. It never deletes data in a storage bucket that holds files; it stops and tells you
              instead.
            </p>
            <button
              type="button"
              className="h-button h-button-ghost"
              disabled={busy || running}
              onClick={() => startJob('/api/transfer/inspect', 'inspect')}
            >
              {preview ? 'Look again' : 'Show what exists'}
            </button>
            {showLog && jobStage === 'inspect' && <JobLog lines={lines} status={status} />}

            {preview && preview.addresses.length === 0 && <p>Nothing is left to delete.</p>}
            {preview && preview.addresses.length > 0 && (
              <>
                <p>
                  <strong>{preview.addresses.length}</strong> resource
                  {preview.addresses.length === 1 ? '' : 's'} will be deleted:
                </p>
                <ul className="h-findings">
                  {preview.addresses.map((address) => (
                    <li key={address}>
                      <code>{address}</code>
                      {preview.protected.includes(address) && ' (deletion protection is on)'}
                    </li>
                  ))}
                </ul>
                {preview.protected.length > 0 && (
                  <label className="h-check">
                    <input
                      type="checkbox"
                      checked={liftProtection}
                      onChange={(e) => setLiftProtection(e.target.checked)}
                    />
                    <span>
                      Also turn off deletion protection (copied from AWS) on the {preview.protected.length}{' '}
                      resource{preview.protected.length === 1 ? '' : 's'} marked above.
                    </span>
                  </label>
                )}
                <label className="h-check">
                  <input
                    type="checkbox"
                    checked={deleteBucket}
                    onChange={(e) => setDeleteBucket(e.target.checked)}
                  />
                  <span>Also delete EasyMigrate's own state bucket afterwards (choose this when you're done).</span>
                </label>
                <label className="h-field">
                  Type the project ID <code>{preview.gcp_project}</code> to confirm
                  <input value={typed} onChange={(e) => setTyped(e.target.value)} spellCheck={false} />
                </label>
                <button
                  type="button"
                  className="h-button h-button-danger"
                  disabled={
                    busy ||
                    running ||
                    !confirmedDestroy ||
                    (preview.protected.length > 0 && !liftProtection)
                  }
                  onClick={() =>
                    startJob('/api/transfer/destroy', 'destroy', {
                      addresses: preview.addresses,
                      remove_protection: liftProtection,
                      delete_state_bucket: deleteBucket,
                    })
                  }
                >
                  Delete everything listed
                </button>
              </>
            )}
            {showLog && jobStage === 'destroy' && <JobLog lines={lines} status={status} />}
          </div>
        </>
      )}
    </section>
  )
}
