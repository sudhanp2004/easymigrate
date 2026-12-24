"""The Postgres (Neon) implementation of the hosted `Store`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from easymigrate.web.models import AuditEvent, JobHistory, User, WorkspaceRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id text PRIMARY KEY,
    email text NOT NULL,
    name text,
    provider text NOT NULL,
    provider_subject text NOT NULL,
    created_at timestamptz NOT NULL,
    last_login_at timestamptz NOT NULL,
    UNIQUE (provider, provider_subject)
);
CREATE INDEX IF NOT EXISTS users_email ON users (lower(email));
CREATE TABLE IF NOT EXISTS sessions (
    token_hash text PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS workspaces (
    id text PRIMARY KEY,
    secret_hash text UNIQUE NOT NULL,
    external_id text NOT NULL,
    region text,
    role_arn text,
    account_id text,
    created_at timestamptz NOT NULL,
    last_active_at timestamptz NOT NULL,
    gcp_project text,
    gcp_sa text,
    gcp_region text,
    user_id text REFERENCES users(id) ON DELETE SET NULL
);
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS gcp_project text;
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS gcp_sa text;
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS gcp_region text;
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS user_id text
    REFERENCES users(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS workspaces_user ON workspaces (user_id);
CREATE TABLE IF NOT EXISTS archives (
    workspace_id text PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    data bytea NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_hits (key text NOT NULL, at timestamptz NOT NULL);
CREATE INDEX IF NOT EXISTS rate_hits_key_at ON rate_hits (key, at);
CREATE TABLE IF NOT EXISTS audit_events (
    id bigserial PRIMARY KEY,
    at timestamptz NOT NULL,
    event text NOT NULL,
    user_id text,
    workspace_id text,
    request_id text,
    ip_hash text,
    detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS audit_at ON audit_events (at DESC);
CREATE INDEX IF NOT EXISTS audit_user ON audit_events (user_id, at DESC);
CREATE TABLE IF NOT EXISTS job_history (
    job_id text PRIMARY KEY,
    workspace_id text NOT NULL,
    user_id text,
    stage text NOT NULL,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    error text
);
CREATE INDEX IF NOT EXISTS job_history_started ON job_history (started_at DESC);
CREATE INDEX IF NOT EXISTS job_history_user ON job_history (user_id, started_at DESC);
"""

_WS = (
    "id, secret_hash, external_id, region, role_arn, account_id, created_at, last_active_at, "
    "gcp_project, gcp_sa, gcp_region, user_id"
)
_USER = "id, email, name, provider, provider_subject, created_at, last_login_at"
_AUDIT = "at, event, user_id, workspace_id, request_id, ip_hash, detail"
_JOB = "job_id, workspace_id, user_id, stage, status, started_at, finished_at, error"


def _where(**filters: str | None) -> tuple[str, list[Any]]:
    clauses = [f"{column} = %s" for column, value in filters.items() if value is not None]
    values = [value for value in filters.values() if value is not None]
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", values


def _and_since(
    where: str, values: list[Any], column: str, since: datetime | None
) -> tuple[str, list[Any]]:
    if since is None:
        return where, values
    clause = f"{column} >= %s"
    return (f"{where} AND {clause}" if where else f" WHERE {clause}"), [*values, since]


class PostgresStore:
    """One short connection per call: traffic is low and Neon suspends idle computes, so a
    pool would mostly hold dead connections. `schema` isolates a test run in its own schema."""

    def __init__(self, url: str, schema: str | None = None) -> None:
        import psycopg

        self._psycopg = psycopg
        self._url = url
        self._options = f"-csearch_path={schema}" if schema else None
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> Any:
        kwargs: dict[str, Any] = {"autocommit": True}
        if self._options:
            kwargs["options"] = self._options
        return self._psycopg.connect(self._url, **kwargs)

    def reset_for_tests(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "TRUNCATE workspaces, archives, rate_hits, users, sessions, audit_events, "
                "job_history CASCADE"
            )

    # workspaces ---------------------------------------------------------------------------
    def create(self, rec: WorkspaceRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO workspaces ({_WS}) VALUES ({', '.join(['%s'] * 12)})",
                (
                    rec.id,
                    rec.secret_hash,
                    rec.external_id,
                    rec.region,
                    rec.role_arn,
                    rec.account_id,
                    rec.created_at,
                    rec.last_active_at,
                    rec.gcp_project,
                    rec.gcp_sa,
                    rec.gcp_region,
                    rec.user_id,
                ),
            )

    def _workspaces(self, where: str, values: list[Any]) -> list[WorkspaceRecord]:
        with self._connect() as conn:
            rows = conn.execute(f"SELECT {_WS} FROM workspaces{where}", values).fetchall()
        return [WorkspaceRecord(*row) for row in rows]

    def by_secret_hash(self, secret_hash: str) -> WorkspaceRecord | None:
        found = self._workspaces(" WHERE secret_hash = %s", [secret_hash])
        return found[0] if found else None

    def by_id(self, workspace_id: str) -> WorkspaceRecord | None:
        found = self._workspaces(" WHERE id = %s", [workspace_id])
        return found[0] if found else None

    def idle_connected(self, cutoff: datetime) -> list[WorkspaceRecord]:
        return self._workspaces(
            " WHERE gcp_sa IS NOT NULL AND user_id IS NULL AND last_active_at < %s", [cutoff]
        )

    def release_access(self, workspace_id: str, cutoff: datetime) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE workspaces SET gcp_sa = NULL, gcp_project = NULL, gcp_region = NULL "
                "WHERE id = %s AND user_id IS NULL AND last_active_at < %s",
                (workspace_id, cutoff),
            )
            return cur.rowcount > 0

    def workspaces_for_user(self, user_id: str) -> list[WorkspaceRecord]:
        return self._workspaces(" WHERE user_id = %s ORDER BY last_active_at DESC", [user_id])

    def update(self, rec: WorkspaceRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE workspaces SET region = %s, role_arn = %s, account_id = %s, "
                "last_active_at = %s, gcp_project = %s, gcp_sa = %s, gcp_region = %s, "
                "user_id = %s WHERE id = %s",
                (
                    rec.region,
                    rec.role_arn,
                    rec.account_id,
                    rec.last_active_at,
                    rec.gcp_project,
                    rec.gcp_sa,
                    rec.gcp_region,
                    rec.user_id,
                    rec.id,
                ),
            )

    def delete(self, workspace_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM workspaces WHERE id = %s", (workspace_id,))

    def save_archive(self, workspace_id: str, data: bytes) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO archives (workspace_id, data, updated_at) "
                "SELECT id, %s, now() FROM workspaces WHERE id = %s "
                "ON CONFLICT (workspace_id) DO UPDATE SET data = EXCLUDED.data, "
                "updated_at = EXCLUDED.updated_at",
                (data, workspace_id),
            )

    def load_archive(self, workspace_id: str) -> bytes | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT data FROM archives WHERE workspace_id = %s", (workspace_id,)
            ).fetchone()
        return bytes(row[0]) if row else None

    def inactive_since(self, cutoff: datetime, user_cutoff: datetime | None = None) -> list[str]:
        user_cutoff = user_cutoff or cutoff
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM workspaces WHERE "
                "(user_id IS NULL AND last_active_at < %s) OR "
                "(user_id IS NOT NULL AND last_active_at < %s) ORDER BY id",
                (cutoff, user_cutoff),
            ).fetchall()
        return [row[0] for row in rows]

    # accounts -----------------------------------------------------------------------------
    def create_user(self, user: User) -> None:
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO users ({_USER}) VALUES ({', '.join(['%s'] * 7)})",
                (
                    user.id,
                    user.email,
                    user.name,
                    user.provider,
                    user.provider_subject,
                    user.created_at,
                    user.last_login_at,
                ),
            )

    def _users(self, where: str, values: list[Any]) -> User | None:
        with self._connect() as conn:
            row = conn.execute(f"SELECT {_USER} FROM users{where}", values).fetchone()
        return User(*row) if row else None

    def user_by_id(self, user_id: str) -> User | None:
        return self._users(" WHERE id = %s", [user_id])

    def user_by_subject(self, provider: str, subject: str) -> User | None:
        return self._users(" WHERE provider = %s AND provider_subject = %s", [provider, subject])

    def user_by_email(self, email: str) -> User | None:
        return self._users(" WHERE lower(email) = lower(%s) ORDER BY created_at LIMIT 1", [email])

    def list_users(self, limit: int = 200) -> list[User]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_USER} FROM users ORDER BY created_at DESC LIMIT %s", (limit,)
            ).fetchall()
        return [User(*row) for row in rows]

    def update_user(self, user: User) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET email = %s, name = %s, last_login_at = %s WHERE id = %s",
                (user.email, user.name, user.last_login_at, user.id),
            )

    def delete_user(self, user_id: str) -> None:
        with self._connect() as conn, conn.transaction():
            # The history is kept for support, but no longer says whose it was.
            conn.execute("UPDATE audit_events SET user_id = NULL WHERE user_id = %s", (user_id,))
            conn.execute("UPDATE job_history SET user_id = NULL WHERE user_id = %s", (user_id,))
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))

    def create_session(
        self, token_hash: str, user_id: str, created_at: datetime, expires_at: datetime
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s)",
                (token_hash, user_id, created_at, expires_at),
            )

    def user_for_session(self, token_hash: str, now: datetime) -> User | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {', '.join('u.' + c.strip() for c in _USER.split(','))} FROM users u "
                "JOIN sessions s ON s.user_id = u.id "
                "WHERE s.token_hash = %s AND s.expires_at > %s",
                (token_hash, now),
            ).fetchone()
        return User(*row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (token_hash,))

    def prune_sessions(self, now: datetime) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at <= %s", (now,))

    # traceability -------------------------------------------------------------------------
    def add_audit(self, event: AuditEvent) -> None:
        from psycopg.types.json import Jsonb

        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO audit_events ({_AUDIT}) VALUES ({', '.join(['%s'] * 7)})",
                (
                    event.at,
                    event.event,
                    event.user_id,
                    event.workspace_id,
                    event.request_id,
                    event.ip_hash,
                    Jsonb(event.detail),
                ),
            )

    def list_audit(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[AuditEvent]:
        where, values = _where(user_id=user_id, workspace_id=workspace_id)
        where, values = _and_since(where, values, "at", since)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_AUDIT} FROM audit_events{where} ORDER BY at DESC LIMIT %s",
                [*values, limit],
            ).fetchall()
        return [AuditEvent(*row) for row in rows]

    def upsert_job(self, job: JobHistory) -> None:
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO job_history ({_JOB}) VALUES ({', '.join(['%s'] * 8)}) "
                "ON CONFLICT (job_id) DO UPDATE SET status = EXCLUDED.status, "
                "finished_at = EXCLUDED.finished_at, error = EXCLUDED.error",
                (
                    job.job_id,
                    job.workspace_id,
                    job.user_id,
                    job.stage,
                    job.status,
                    job.started_at,
                    job.finished_at,
                    job.error,
                ),
            )

    def list_jobs(
        self,
        limit: int = 100,
        user_id: str | None = None,
        workspace_id: str | None = None,
        since: datetime | None = None,
    ) -> list[JobHistory]:
        where, values = _where(user_id=user_id, workspace_id=workspace_id)
        where, values = _and_since(where, values, "started_at", since)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_JOB} FROM job_history{where} ORDER BY started_at DESC LIMIT %s",
                [*values, limit],
            ).fetchall()
        return [JobHistory(*row) for row in rows]

    # rate limits --------------------------------------------------------------------------
    def hit(self, key: str, window_s: int, limit: int, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        cutoff = now - timedelta(seconds=window_s)
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))
            conn.execute("DELETE FROM rate_hits WHERE key = %s AND at <= %s", (key, cutoff))
            row = conn.execute("SELECT count(*) FROM rate_hits WHERE key = %s", (key,)).fetchone()
            assert row is not None
            if row[0] >= limit:
                return False
            conn.execute("INSERT INTO rate_hits (key, at) VALUES (%s, %s)", (key, now))
            return True

    def prune_rate_hits(self, cutoff: datetime) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM rate_hits WHERE at <= %s", (cutoff,))
