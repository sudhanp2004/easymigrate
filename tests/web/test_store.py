"""Store contract: MemoryStore always, PostgresStore when a test database is configured."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from easymigrate.web.store import AuditEvent, JobHistory, User, WorkspaceRecord

T0 = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)


def _rec(id_="a" * 32, secret_hash="h1") -> WorkspaceRecord:
    return WorkspaceRecord(
        id=id_,
        secret_hash=secret_hash,
        external_id="e" * 32,
        region=None,
        role_arn=None,
        account_id=None,
        created_at=T0,
        last_active_at=T0,
    )


def test_create_lookup_update(store):
    rec = _rec()
    store.create(rec)
    assert store.by_secret_hash("h1") == rec
    assert store.by_secret_hash("nope") is None

    rec.region, rec.role_arn, rec.account_id = "ap-south-1", "arn:r", "123456789012"
    rec.gcp_project, rec.gcp_sa, rec.gcp_region = "my-proj-1", "em-aaaaaaaa@op", "asia-south1"
    store.update(rec)
    got = store.by_secret_hash("h1")
    assert got.account_id == "123456789012"
    assert (got.gcp_project, got.gcp_sa, got.gcp_region) == (
        "my-proj-1",
        "em-aaaaaaaa@op",
        "asia-south1",
    )


def test_archive_round_trip_and_delete_cascades(store):
    store.create(_rec())
    assert store.load_archive("a" * 32) is None
    store.save_archive("a" * 32, b"one")
    store.save_archive("a" * 32, b"two")
    assert store.load_archive("a" * 32) == b"two"

    store.delete("a" * 32)
    assert store.by_secret_hash("h1") is None
    assert store.load_archive("a" * 32) is None


def test_inactive_since(store):
    old = _rec("o" * 32, "ho")
    new = _rec("n" * 32, "hn")
    new.last_active_at = T0 + timedelta(days=8)
    store.create(old)
    store.create(new)
    assert store.inactive_since(T0 + timedelta(days=1)) == ["o" * 32]


def test_hit_limits_within_window(store):
    for i in range(3):
        assert store.hit("ip:1", 3600, 3, now=T0 + timedelta(minutes=i)) is True
    assert store.hit("ip:1", 3600, 3, now=T0 + timedelta(minutes=5)) is False
    assert store.hit("ip:2", 3600, 3, now=T0 + timedelta(minutes=5)) is True
    # an hour after the first hit, its slot is free again
    assert store.hit("ip:1", 3600, 3, now=T0 + timedelta(minutes=61)) is True


def _user(id_="u1", provider="google", subject="g-1", email="a@example.com") -> User:
    return User(
        id=id_,
        email=email,
        name="Ada",
        provider=provider,
        provider_subject=subject,
        created_at=T0,
        last_login_at=T0,
    )


def test_users_are_found_by_id_subject_and_email_ignoring_case(store):
    store.create_user(_user())
    assert store.user_by_id("u1").email == "a@example.com"
    assert store.user_by_subject("google", "g-1").id == "u1"
    assert store.user_by_subject("github", "g-1") is None
    assert store.user_by_email("A@Example.COM").id == "u1"
    assert store.user_by_email("nobody@example.com") is None


def test_update_user_changes_name_email_and_last_login(store):
    store.create_user(_user())
    user = store.user_by_id("u1")
    user.name, user.email, user.last_login_at = "Ada L", "ada@example.com", T0 + timedelta(days=1)
    store.update_user(user)
    got = store.user_by_id("u1")
    assert (got.name, got.email, got.last_login_at) == (
        "Ada L",
        "ada@example.com",
        user.last_login_at,
    )


def test_sessions_resolve_until_they_expire_and_can_be_deleted(store):
    store.create_user(_user())
    store.create_session("h1", "u1", T0, T0 + timedelta(days=30))
    assert store.user_for_session("h1", T0 + timedelta(days=1)).id == "u1"
    assert store.user_for_session("h1", T0 + timedelta(days=31)) is None
    assert store.user_for_session("unknown", T0) is None
    store.delete_session("h1")
    assert store.user_for_session("h1", T0 + timedelta(days=1)) is None


def test_prune_sessions_drops_only_the_expired(store):
    store.create_user(_user())
    store.create_session("old", "u1", T0, T0 + timedelta(days=1))
    store.create_session("new", "u1", T0, T0 + timedelta(days=30))
    store.prune_sessions(T0 + timedelta(days=2))
    assert store.user_for_session("old", T0 + timedelta(hours=1)) is None
    assert store.user_for_session("new", T0 + timedelta(days=2)).id == "u1"


def test_deleting_a_user_removes_sessions_and_unlinks_workspaces(store):
    store.create_user(_user())
    store.create_session("h1", "u1", T0, T0 + timedelta(days=30))
    owned = _rec("o" * 32, "ho")
    owned.user_id = "u1"
    store.create(owned)

    store.delete_user("u1")

    assert store.user_by_id("u1") is None
    assert store.user_for_session("h1", T0) is None
    assert store.by_id("o" * 32).user_id is None


def test_workspaces_by_id_and_by_owner(store):
    store.create_user(_user())
    mine_old, mine_new, other = _rec("a" * 32, "h-a"), _rec("b" * 32, "h-b"), _rec("c" * 32, "h-c")
    mine_old.user_id = mine_new.user_id = "u1"
    mine_new.last_active_at = T0 + timedelta(hours=1)
    for rec in (mine_old, mine_new, other):
        store.create(rec)

    assert store.by_id("a" * 32).user_id == "u1"
    assert store.by_id("z" * 32) is None
    assert [r.id for r in store.workspaces_for_user("u1")] == ["b" * 32, "a" * 32]
    assert store.workspaces_for_user("nobody") == []


def test_signed_in_workspaces_are_kept_longer_than_anonymous_ones(store):
    store.create_user(_user())
    anonymous, owned = _rec("a" * 32, "h-a"), _rec("b" * 32, "h-b")
    owned.user_id = "u1"
    store.create(anonymous)
    store.create(owned)

    # both idle since T0; anonymous cutoff is later than the signed-in one
    cutoff, user_cutoff = T0 + timedelta(days=7), T0 - timedelta(days=1)
    assert store.inactive_since(cutoff, user_cutoff) == ["a" * 32]
    assert store.inactive_since(cutoff) == ["a" * 32, "b" * 32]


def test_audit_events_are_listed_newest_first_and_can_be_filtered(store):
    store.add_audit(AuditEvent(T0, "login", user_id="u1", detail={"provider": "google"}))
    store.add_audit(AuditEvent(T0 + timedelta(minutes=1), "scan.start", workspace_id="w1"))
    store.add_audit(
        AuditEvent(T0 + timedelta(minutes=2), "apply.start", user_id="u1", workspace_id="w1")
    )

    assert [e.event for e in store.list_audit()] == ["apply.start", "scan.start", "login"]
    assert [e.event for e in store.list_audit(user_id="u1")] == ["apply.start", "login"]
    assert [e.event for e in store.list_audit(workspace_id="w1", limit=1)] == ["apply.start"]
    assert store.list_audit(user_id="u1")[1].detail == {"provider": "google"}


def test_job_history_is_updated_in_place_and_filtered(store):
    store.upsert_job(JobHistory("j1", "w1", "u1", "apply", "running", T0))
    store.upsert_job(JobHistory("j2", "w2", None, "scan", "succeeded", T0 + timedelta(minutes=1)))
    store.upsert_job(
        JobHistory("j1", "w1", "u1", "apply", "failed", T0, T0 + timedelta(minutes=5), "boom")
    )

    jobs = store.list_jobs()
    assert [j.job_id for j in jobs] == ["j2", "j1"]
    j1 = store.list_jobs(user_id="u1")[0]
    assert (j1.status, j1.error, j1.finished_at) == ("failed", "boom", T0 + timedelta(minutes=5))
    assert [j.job_id for j in store.list_jobs(workspace_id="w2")] == ["j2"]


def test_listing_since_a_time_and_listing_users_newest_first(store):
    store.add_audit(AuditEvent(at=T0 - timedelta(days=10), event="old"))
    store.add_audit(AuditEvent(at=T0, event="new"))
    assert [e.event for e in store.list_audit(10, since=T0 - timedelta(days=1))] == ["new"]
    assert [e.event for e in store.list_audit(10, workspace_id=None, since=None)] == ["new", "old"]

    store.upsert_job(JobHistory("jo", "w", None, "scan", "succeeded", T0 - timedelta(days=10)))
    store.upsert_job(JobHistory("jn", "w", None, "scan", "succeeded", T0))
    assert [j.job_id for j in store.list_jobs(10, since=T0 - timedelta(days=1))] == ["jn"]
    assert [
        j.job_id for j in store.list_jobs(10, workspace_id="w", since=T0 - timedelta(days=1))
    ] == ["jn"]

    for n, days in (("u1", 5), ("u2", 1)):
        store.create_user(
            User(n, f"{n}@example.com", n, "google", n, T0 - timedelta(days=days), T0)
        )
    assert [u.id for u in store.list_users()] == ["u2", "u1"]
    assert [u.id for u in store.list_users(limit=1)] == ["u2"]


def test_idle_workspaces_that_hold_a_google_access_account(store):
    idle = _rec("i" * 32, "hi")
    idle.gcp_sa, idle.gcp_project = "em-i@op", "my-proj-1"
    recent = _rec("r" * 32, "hr")
    recent.gcp_sa, recent.last_active_at = "em-r@op", T0 + timedelta(days=5)
    owned = _rec("w" * 32, "hw")
    owned.gcp_sa = "em-w@op"
    plain = _rec("p" * 32, "hp")
    for rec in (idle, recent, owned, plain):
        store.create(rec)
    store.create_user(User("u", "u@example.com", "u", "google", "u", T0, T0))
    owned.user_id = "u"
    store.update(owned)

    found = store.idle_connected(T0 + timedelta(days=1))

    assert [r.id for r in found] == ["i" * 32]


def test_release_access_clears_only_the_google_fields_and_only_when_still_idle(store):
    rec = _rec()
    rec.region, rec.gcp_sa, rec.gcp_project, rec.gcp_region = "ap-south-1", "em@op", "p-1", "r"
    store.create(rec)
    later = T0 + timedelta(days=1)

    assert store.release_access(rec.id, T0 - timedelta(days=1)) is False  # active since then
    assert store.by_id(rec.id).gcp_sa == "em@op"

    assert store.release_access(rec.id, later) is True
    got = store.by_id(rec.id)
    assert (got.gcp_sa, got.gcp_project, got.gcp_region) == (None, None, None)
    assert got.region == "ap-south-1"  # nothing else touched
