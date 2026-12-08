import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { SiteLayout } from "../SiteLayout";

interface Stats {
  from: string;
  to: string;
  totals: Record<string, number>;
  funnel: { step: string; count: number }[];
  daily: {
    day: string;
    visitors: number;
    page_views: number;
    scans: number;
    sign_ins: number;
  }[];
  pages: Record<string, number>;
  sources: { name: string; visitors: number }[];
  events: Record<string, number>;
  jobs: Record<string, Record<string, number>>;
  scanned_services: Record<string, number>;
  scan_regions: Record<string, number>;
  accounts: {
    id: string;
    email: string;
    name: string | null;
    provider: string;
    created_at: string;
    last_login_at: string;
    migrations_started: number;
  }[];
}

const DAYS = [7, 30, 90];

function Counts({
  title,
  data,
}: {
  title: string;
  data: Record<string, number>;
}) {
  const rows = Object.entries(data);
  return (
    <div className="h-card">
      <h3>{title}</h3>
      {rows.length === 0 ? (
        <p>Nothing yet.</p>
      ) : (
        <table className="h-table">
          <tbody>
            {rows.map(([name, n]) => (
              <tr key={name}>
                <td>{name}</td>
                <td>{n}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** For the site's owner: who is using EasyMigrate and how far they get. Admins only. */
export function Usage() {
  const [days, setDays] = useState(30);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api<Stats>(`/api/admin/stats?days=${days}`)
      .then(setStats)
      .catch((e: Error) => setError(e.message));
  }, [days]);

  return (
    <SiteLayout>
      <section className="h-page">
        <h1>Usage</h1>
        {error && <p role="alert">{error}</p>}
        {!error && !stats && <p>Loading…</p>}
        {stats && (
          <>
            <p>
              Last{" "}
              {DAYS.map((d) => (
                <button
                  key={d}
                  type="button"
                  className="h-link"
                  disabled={d === days}
                  onClick={() => setDays(d)}
                >
                  {d} days{" "}
                </button>
              ))}
            </p>
            <div className="h-card">
              <h3>Totals</h3>
              <table className="h-table">
                <tbody>
                  {Object.entries(stats.totals).map(([k, v]) => (
                    <tr key={k}>
                      <td>{k.replace(/_/g, " ")}</td>
                      <td>{v}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="h-card">
              <h3>How far people get</h3>
              <table className="h-table">
                <tbody>
                  {stats.funnel.map((f) => (
                    <tr key={f.step}>
                      <td>{f.step}</td>
                      <td>{f.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="h-card">
              <h3>Per day</h3>
              <table className="h-table">
                <thead>
                  <tr>
                    <th>Day</th>
                    <th>Visitors</th>
                    <th>Page views</th>
                    <th>Scans</th>
                    <th>Sign-ins</th>
                  </tr>
                </thead>
                <tbody>
                  {[...stats.daily].reverse().map((d) => (
                    <tr key={d.day}>
                      <td>{d.day}</td>
                      <td>{d.visitors}</td>
                      <td>{d.page_views}</td>
                      <td>{d.scans}</td>
                      <td>{d.sign_ins}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Counts
              title="Where visitors came from"
              data={Object.fromEntries(
                stats.sources.map((s) => [s.name, s.visitors]),
              )}
            />
            <Counts title="Pages" data={stats.pages} />
            <Counts title="What gets scanned" data={stats.scanned_services} />
            <Counts title="Regions scanned" data={stats.scan_regions} />
            <Counts title="Everything that happened" data={stats.events} />
            <div className="h-card">
              <h3>Jobs</h3>
              <table className="h-table">
                <tbody>
                  {Object.entries(stats.jobs).map(([stage, by]) => (
                    <tr key={stage}>
                      <td>{stage}</td>
                      <td>
                        {Object.entries(by)
                          .map(([s, n]) => `${s}: ${n}`)
                          .join(", ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="h-card">
              <h3>Accounts ({stats.accounts.length})</h3>
              <table className="h-table">
                <thead>
                  <tr>
                    <th>Email</th>
                    <th>Name</th>
                    <th>With</th>
                    <th>Joined</th>
                    <th>Last seen</th>
                    <th>Migrations</th>
                  </tr>
                </thead>
                <tbody>
                  {stats.accounts.map((a) => (
                    <tr key={a.id}>
                      <td>{a.email}</td>
                      <td>{a.name ?? ""}</td>
                      <td>{a.provider}</td>
                      <td>{a.created_at.slice(0, 10)}</td>
                      <td>{a.last_login_at.slice(0, 10)}</td>
                      <td>{a.migrations_started}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>
    </SiteLayout>
  );
}
