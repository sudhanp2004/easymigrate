import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../../api/client'
import type { JobRecord } from '../../api/types'
import { useJobStream } from '../../api/useJobStream'
import type { HostedPageProps } from '../types'

const KEYS_PAGE = 'https://dashboard.render.com/settings#api-keys'

/** Render has no role to create: a read-only key is pasted, used for one scan and forgotten. So
 * connecting and scanning are a single step here. */
export function ConnectRender({ project }: HostedPageProps) {
  const scanned = project.state?.source?.cloud === 'render'
  const [key, setKey] = useState('')
  const [workspace, setWorkspace] = useState('')
  const [jobId, setJobId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const { status, error: jobError } = useJobStream(jobId)

  useEffect(() => {
    if (status) project.refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status])

  async function scan(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      const job = await api<JobRecord>('/api/render/scan', {
        method: 'POST',
        body: JSON.stringify({ api_key: key.trim(), workspace: workspace.trim() }),
      })
      setKey('')
      setJobId(job.id)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'The scan could not start.')
    } finally {
      setBusy(false)
    }
  }

  const running = jobId !== null && status === null

  return (
    <>
      <p className="h-lead">
        EasyMigrate needs to <strong>read</strong> your Render workspace. You make a read-only key, it is
        used for one scan, and it is never saved.
      </p>

      <div className="h-card">
        <h2>
          <span className="h-num">1</span> Create a read-only key in Render
        </h2>
        <a className="h-button" href={KEYS_PAGE} target="_blank" rel="noopener noreferrer">
          Open Render's API keys ↗
        </a>
        <ol className="h-steps">
          <li>
            Click <strong>Create API Key</strong> and give it a name.
          </li>
          <li>
            For permissions, choose <strong>Read only</strong>. EasyMigrate never needs more than that.
          </li>
          <li>Create it and copy the key.</li>
        </ol>
        <details className="h-details">
          <summary>What does EasyMigrate do with it?</summary>
          <p>
            It reads your services, databases, Key Value instances and domains. A read-only key can also
            see the values of your environment variables. EasyMigrate keeps their <em>names</em> and
            throws the values away as they arrive; it only notes which ones point at a database it found.
          </p>
          <p>Delete the key in Render as soon as the scan is done. You won't need it again.</p>
        </details>
      </div>

      <form className="h-card" onSubmit={scan}>
        <h2>
          <span className="h-num">2</span> Paste the key and scan
        </h2>
        <label className="h-field">
          Render API key
          <input
            type="password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="rnd_…"
            spellCheck={false}
            autoComplete="off"
            required
          />
        </label>
        <label className="h-field">
          Workspace (only if your key can see several)
          <input
            value={workspace}
            onChange={(e) => setWorkspace(e.target.value)}
            spellCheck={false}
            autoComplete="off"
          />
        </label>
        {running ? (
          <p className="h-working">
            <span className="h-spinner" aria-hidden="true" /> Reading your Render workspace…
          </p>
        ) : (
          <button type="submit" className="h-button" disabled={busy || !key.trim()}>
            {busy ? 'Checking the key…' : 'Scan Render'}
          </button>
        )}
        {status === 'failed' && <p className="error">{jobError}</p>}
        {error && <p className="error">{error}</p>}
      </form>

      {scanned && !running && (
        <div className="h-card h-success">
          <p>
            Your Render workspace has been scanned. You can delete the API key in Render now.
          </p>
          <Link className="h-button" to="/app/review">
            Next: review what was found
          </Link>
        </div>
      )}
    </>
  )
}
