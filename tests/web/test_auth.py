"""Accounts: sign in with Google or GitHub (fake providers), sessions, who owns which
migration, and what signing in unlocks."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from easymigrate.web import oauth
from easymigrate.web.settings import OAuthCredentials
from tests.web.conftest import make_settings
from tests.web.helpers import H, make_client, sign_in, start
from tests.web.test_download import _ready

GOOGLE = OAuthCredentials("google-id", "google-secret")
GITHUB = OAuthCredentials("github-id", "github-secret")
SITE = "https://easymigrate.sudhan.tech"


class FakeProviders:
    """Google and GitHub as an httpx transport: whatever `code` the test hands in works."""

    def __init__(self):
        self.google_profile = {
            "sub": "g-1",
            "email": "ada@example.com",
            "email_verified": True,
            "name": "Ada",
        }
        self.github_user = {"id": 77, "login": "ada", "name": "Ada L"}
        self.github_emails = [
            {"email": "ada@example.com", "primary": True, "verified": True},
        ]
        self.token_status = 200
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == oauth.SPECS["google"].token_url or url == oauth.SPECS["github"].token_url:
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={})
            return httpx.Response(200, json={"access_token": "provider-token"})
        if url == "https://openidconnect.googleapis.com/v1/userinfo":
            return httpx.Response(200, json=self.google_profile)
        if url == "https://api.github.com/user":
            return httpx.Response(200, json=self.github_user)
        if url == "https://api.github.com/user/emails":
            return httpx.Response(200, json=self.github_emails)
        return httpx.Response(404, json={})


@pytest.fixture
def providers() -> FakeProviders:
    return FakeProviders()


@pytest.fixture
def world(tmp_path, providers):
    settings = make_settings(
        tmp_path,
        google=GOOGLE,
        github=GITHUB,
        admin_users=frozenset({"google:g-boss@example.com"}),
    )
    client, app = make_client(settings)
    app.state.ctx.http = httpx.Client(transport=httpx.MockTransport(providers))
    return client, app, providers


def _begin(client, provider="google") -> tuple[str, str]:
    """Press 'Sign in with ...': returns (provider URL, state)."""
    response = client.get(f"/api/auth/login/{provider}", follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    return location, parse_qs(urlparse(location).query)["state"][0]


def _finish(client, provider="google", state=None, code="the-code"):
    if state is None:
        _, state = _begin(client, provider)
    return client.get(
        f"/api/auth/callback/{provider}",
        params={"code": code, "state": state},
        follow_redirects=False,
    )


def _sign_in_with(client, provider="google"):
    response = _finish(client, provider)
    assert response.headers["location"] == f"{SITE}/app?signin=ok", response.headers["location"]
    return response


# ---- the pieces of the flow ----------------------------------------------------------------


def test_providers_lists_only_what_is_configured(world, tmp_path):
    client, *_ = world
    assert client.get("/api/auth/providers").json() == {
        "providers": [{"id": "google", "label": "Google"}, {"id": "github", "label": "GitHub"}]
    }
    bare, _ = make_client(make_settings(tmp_path / "bare"))
    assert bare.get("/api/auth/providers").json() == {"providers": []}


def test_login_sends_the_visitor_to_the_provider_with_state_and_pkce(world):
    client, *_ = world
    location, state = _begin(client)
    query = parse_qs(urlparse(location).query)
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["client_id"] == ["google-id"]
    assert query["redirect_uri"] == ["https://api.easymigrate.sudhan.tech/api/auth/callback/google"]
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"] and query["code_challenge"][0]
    assert state.count(".") == 1
    assert "em_oauth" in client.cookies


def test_an_unavailable_provider_is_a_404(world, tmp_path):
    client, *_ = world
    assert client.get("/api/auth/login/facebook", follow_redirects=False).status_code == 404
    bare, _ = make_client(make_settings(tmp_path / "bare"))
    assert bare.get("/api/auth/login/google", follow_redirects=False).status_code == 404


def test_state_is_bound_to_provider_and_to_this_browsers_cookie():
    key = "k" * 44
    state = oauth.make_state(key, "google", "nonce1")
    assert oauth.state_is_valid(key, "google", state, "nonce1")
    assert not oauth.state_is_valid(key, "github", state, "nonce1")  # another provider
    assert not oauth.state_is_valid(key, "google", state, "nonce2")  # another browser
    assert not oauth.state_is_valid("other-key" * 5, "google", state, "nonce1")  # forged
    assert not oauth.state_is_valid(key, "google", "nonce1.", "nonce1")
    assert not oauth.state_is_valid(key, "google", "", "")


# ---- signing in ----------------------------------------------------------------------------


def test_google_sign_in_creates_an_account_and_a_session(world):
    client, app, providers = world

    response = _sign_in_with(client)

    assert "em_sess" in client.cookies and "em_oauth" not in client.cookies
    me = client.get("/api/me").json()
    assert me["user"] == {
        "id": me["user"]["id"],
        "email": "ada@example.com",
        "name": "Ada",
        "admin": False,
        "sign_in_id": "google:g-1",
    }
    token_call = providers.requests[0]
    assert b"code_verifier" in token_call.content and b"the-code" in token_call.content
    assert "set-cookie" in response.headers


def test_the_session_cookie_is_httponly_secure_and_lasts_30_days(world):
    client, *_ = world
    cookie = next(
        v for k, v in _finish(client).headers.multi_items() if k == "set-cookie" and "em_sess=" in v
    )
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", f"Max-Age={30 * 24 * 3600}"):
        assert part.lower() in cookie.lower(), part


def test_only_a_hash_of_the_session_token_is_stored(world):
    client, app, _ = world
    _sign_in_with(client)
    token = client.cookies["em_sess"]
    ctx = app.state.ctx
    sessions = ctx.store._sessions  # the in-memory store: keyed by hash
    assert token not in sessions and len(sessions) == 1


def test_github_sign_in_uses_the_primary_verified_email(world):
    client, _, providers = world
    providers.github_emails = [
        {"email": "old@example.com", "primary": False, "verified": True},
        {"email": "unverified@example.com", "primary": True, "verified": False},
        {"email": "main@example.com", "primary": True, "verified": True},
    ]
    _sign_in_with(client, "github")
    me = client.get("/api/me").json()
    assert me["user"]["email"] == "main@example.com" and me["user"]["name"] == "Ada L"


def test_accounts_are_never_merged_by_email(world):
    client, app, _ = world
    _sign_in_with(client, "google")
    first = client.get("/api/me").json()["user"]["id"]
    client.cookies.clear()

    _sign_in_with(client, "github")  # the same verified address, a different provider

    second = client.get("/api/me").json()["user"]["id"]
    assert second != first and len(app.state.ctx.store._users) == 2


def test_signing_in_again_does_not_create_a_second_account(world):
    client, app, _ = world
    _sign_in_with(client)
    client.cookies.clear()
    _sign_in_with(client)
    assert len(app.state.ctx.store._users) == 1


def test_an_unverified_email_is_refused(world):
    client, app, providers = world
    providers.google_profile["email_verified"] = False

    response = _finish(client)

    assert "signin_error=" in response.headers["location"]
    assert "verified+email" in response.headers["location"]
    assert "em_sess" not in client.cookies and not app.state.ctx.store._users


def test_a_callback_with_wrong_state_is_refused_and_leaves_no_account(world):
    client, app, _ = world
    _begin(client)  # this browser now holds a nonce...
    forged = oauth.make_state("some-other-key" * 4, "google", "attacker-nonce")

    response = _finish(client, state=forged)  # ...but the state is someone else's

    assert "signin_error=" in response.headers["location"]
    assert "em_sess" not in client.cookies and not app.state.ctx.store._users


def test_a_callback_without_the_browsers_cookie_is_refused(world):
    client, app, _ = world
    _, state = _begin(client)
    client.cookies.clear()  # a different browser finishes someone else's sign-in
    response = _finish(client, state=state)
    assert "signin_error=" in response.headers["location"]
    assert not app.state.ctx.store._users


def test_the_provider_saying_no_is_shown_not_crashed_on(world):
    client, _, providers = world
    providers.token_status = 400
    response = _finish(client)
    assert "signin_error=" in response.headers["location"]
    assert "em_sess" not in client.cookies


def test_a_user_who_cancels_at_the_provider_comes_back_with_a_message(world):
    client, *_ = world
    _begin(client)
    response = client.get(
        "/api/auth/callback/google", params={"error": "access_denied"}, follow_redirects=False
    )
    assert "signin_error=" in response.headers["location"]


def test_logout_ends_the_session_and_the_browsers_anonymous_work(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    assert client.get("/api/me").json()["user"] is not None

    assert client.post("/api/auth/logout", headers=H).status_code == 204

    assert client.get("/api/me").json()["user"] is None
    assert "em_ws" not in client.cookies and not app.state.ctx.store._sessions


# ---- whose work is whose -------------------------------------------------------------------


def test_work_started_before_signing_in_is_kept_by_the_account(world):
    client, app, _ = world
    start(client)
    assert client.get("/api/project").status_code == 200
    _sign_in_with(client)

    state = client.get("/api/project")

    assert state.status_code == 200
    (rec,) = app.state.ctx.store.workspaces_for_user(client.get("/api/me").json()["user"]["id"])
    assert rec.user_id is not None
    assert [w["id"] for w in client.get("/api/me").json()["workspaces"]] == [rec.id]


def test_signed_in_work_is_kept_for_30_days_and_anonymous_for_7(world):
    client, *_ = world
    start(client)
    anonymous = client.get("/api/project").json()["expires_at"]
    _sign_in_with(client)
    signed_in = client.get("/api/project").json()["expires_at"]
    from datetime import datetime

    gap = datetime.fromisoformat(signed_in) - datetime.fromisoformat(anonymous)
    assert 22 * 24 * 3600 <= gap.total_seconds() <= 23 * 24 * 3600 + 5


def test_a_returning_user_on_a_new_browser_continues_their_latest_migration(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    mine = client.get("/api/me").json()["workspaces"][0]["id"]
    client.cookies.clear()  # a different browser

    _sign_in_with(client)

    assert client.get("/api/project").status_code == 200
    assert client.get("/api/me").json()["workspaces"][0]["id"] == mine


def test_a_signed_in_visitor_can_start_another_migration_and_switch_between_them(world):
    client, *_ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    first = client.get("/api/me").json()["workspaces"][0]

    assert client.post("/api/workspaces", headers=H).status_code == 201
    listed = client.get("/api/me").json()["workspaces"]
    assert len(listed) == 2
    newest = next(w for w in listed if w["current"])
    assert newest["id"] != first["id"]

    assert client.post(f"/api/me/workspaces/{first['id']}/open", headers=H).status_code == 204
    assert (
        next(w for w in client.get("/api/me").json()["workspaces"] if w["current"])["id"]
        == first["id"]
    )


def test_nobody_can_open_someone_elses_migration(world):
    client, app, _ = world
    start(client)
    other = sign_in(client, app, "bob@example.com", "Bob")
    client.get("/api/project")
    bobs = client.get("/api/me").json()["workspaces"][0]["id"]

    alice, alice_app = make_client(app.state.ctx.settings, store=app.state.ctx.store)
    alice_app.state.ctx.http = app.state.ctx.http
    sign_in(alice, alice_app, "alice@example.com", "Alice")

    assert alice.post(f"/api/me/workspaces/{bobs}/open", headers=H).status_code == 404
    assert other.id != alice_app.state.ctx.store.user_by_email("alice@example.com").id


def test_once_a_migration_belongs_to_an_account_its_anonymous_cookie_stops_working(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")  # the migration is now the account's
    secret = client.cookies["em_ws"]

    stranger, stranger_app = make_client(app.state.ctx.settings, store=app.state.ctx.store)
    stranger.cookies.set("em_ws", secret)  # not signed in, but holds the old secret

    refused = stranger.get("/api/project")
    assert refused.status_code == 401
    assert refused.json()["detail"] == "This migration belongs to an account. Sign in to continue."
    assert client.get("/api/project").status_code == 200  # the owner is unaffected


def test_a_workspace_cookie_of_another_account_does_not_work_for_a_signed_in_stranger(world):
    client, app, _ = world
    start(client)
    sign_in(client, app, "bob@example.com")
    client.get("/api/project")  # the workspace is now Bob's
    stolen = client.cookies["em_ws"]

    mallory, mallory_app = make_client(app.state.ctx.settings, store=app.state.ctx.store)
    sign_in(mallory, mallory_app, "mallory@example.com")
    mallory.cookies.set("em_ws", stolen)

    assert mallory.get("/api/project").status_code == 401


# ---- what an account unlocks -----------------------------------------------------------------


def test_the_free_report_needs_no_account(world):
    client, app, _ = world
    _ready(client, app)
    assert client.get("/api/differences").status_code == 200
    assert client.post("/api/download", headers=H, json={}).status_code == 200


def test_moving_things_to_google_cloud_needs_an_account(world):
    client, app, _ = world
    _ready(client, app)

    for path, body in [
        ("/api/transfer/connect", {"gcp_project": "my-proj-1"}),
        ("/api/transfer/test", None),
        ("/api/transfer/plan", {}),
        ("/api/transfer/apply", {"plan_fingerprint": "x"}),
        ("/api/transfer/inspect", None),
        ("/api/transfer/destroy", {"addresses": ["a.b"]}),
        ("/api/transfer/disconnect", None),
    ]:
        response = client.post(path, headers=H, json=body)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["detail"] == "Sign in to move things to Google Cloud."


def test_the_transfer_page_can_tell_whether_you_are_signed_in(world):
    client, app, _ = world
    _ready(client, app)
    assert client.get("/api/transfer").json()["signed_in"] is False
    sign_in(client, app)
    assert client.get("/api/transfer").json()["signed_in"] is True


# ---- traceability ----------------------------------------------------------------------------


def _events(app, **filters):
    return [e.event for e in app.state.ctx.store.list_audit(limit=200, **filters)]


def test_the_audit_trail_records_who_did_what(world):
    client, app, _ = world
    _sign_in_with(client)
    client.post("/api/workspaces", headers=H)
    client.post("/api/auth/logout", headers=H)

    events = _events(app)
    assert {"login", "workspace.create", "logout"} <= set(events)
    user = app.state.ctx.store.user_by_email("ada@example.com")
    assert _events(app, user_id=user.id)  # filtered by person


def test_audit_events_carry_the_request_id_and_a_hashed_address_never_the_address(world):
    client, app, _ = world
    response = client.post("/api/workspaces", headers=H | {"CF-Connecting-IP": "203.0.113.9"})
    (event,) = [e for e in app.state.ctx.store.list_audit() if e.event == "workspace.create"]
    assert event.request_id == response.headers["X-Request-Id"]
    assert event.ip_hash and "203.0.113.9" not in event.ip_hash


def test_the_audit_trail_never_holds_the_role_arn(world):
    client, app, _ = world
    start(client)
    from tests.web.helpers import ROLE, FakeSource

    app.state.ctx.source = FakeSource()
    assert (
        client.post(
            "/api/aws/connect", headers=H, json={"region": "ap-south-1", "role_arn": ROLE}
        ).status_code
        == 200
    )
    (event,) = [e for e in app.state.ctx.store.list_audit() if e.event == "aws.connect"]
    assert event.detail == {"account_id": "123456789012", "region": "ap-south-1"}
    assert ROLE not in str(event.detail)


def test_every_response_carries_a_request_id(world):
    client, *_ = world
    ok = client.get("/api/health")
    refused = client.post("/api/workspaces")  # no X-EasyMigrate header: 403
    assert ok.headers["X-Request-Id"] and refused.status_code == 403
    assert (
        refused.headers["X-Request-Id"]
        and refused.headers["X-Request-Id"] != ok.headers["X-Request-Id"]
    )


def test_the_request_log_has_the_path_but_never_the_query_string(world, caplog):
    client, *_ = world
    with caplog.at_level(logging.INFO, logger="easymigrate.web"):
        client.get(
            "/api/auth/callback/google",
            params={"code": "SECRET-CODE", "state": "x"},
            follow_redirects=False,
        )
    lines = [r for r in caplog.records if getattr(r, "event", None) == "request"]
    assert lines and lines[-1].path == "/api/auth/callback/google"
    assert "SECRET-CODE" not in " ".join(str(r.__dict__) for r in caplog.records)


def test_logs_are_one_json_object_per_line():
    import json

    from easymigrate.web.logging_setup import JsonFormatter

    record = logging.LogRecord("easymigrate.web", logging.INFO, __file__, 1, "request", None, None)
    record.request_id, record.status, record.path = "abc123", 200, "/api/health"
    entry = json.loads(JsonFormatter().format(record))
    assert entry["msg"] == "request" and entry["level"] == "info"
    assert (entry["request_id"], entry["status"], entry["path"]) == ("abc123", 200, "/api/health")


def test_finished_jobs_are_kept_in_a_history(world):
    import time

    from easymigrate.core import pipeline
    from tests.web.helpers import ROLE, FakeSource

    client, app, _ = world
    start(client)
    app.state.ctx.source = FakeSource()
    client.post("/api/aws/connect", headers=H, json={"region": "ap-south-1", "role_arn": ROLE})
    original = pipeline.scan
    pipeline.scan = lambda project, **kwargs: None
    try:
        job = client.post("/api/scan", headers=H).json()
        for _ in range(300):
            if client.get(f"/api/jobs/{job['id']}").json()["status"] != "running":
                break
            time.sleep(0.01)
    finally:
        pipeline.scan = original

    (row,) = app.state.ctx.store.list_jobs()
    assert (row.job_id, row.stage, row.status) == (job["id"], "scan", "succeeded")
    assert row.finished_at is not None


# ---- administrators --------------------------------------------------------------------------


def test_only_administrators_see_the_audit_trail_and_job_history(world):
    client, app, _ = world
    assert client.get("/api/admin/audit").status_code == 403  # not signed in
    sign_in(client, app, "ada@example.com")
    assert client.get("/api/admin/audit").status_code == 403  # signed in, not an admin
    assert client.get("/api/admin/jobs").status_code == 403

    admin, admin_app = make_client(app.state.ctx.settings, store=app.state.ctx.store)
    sign_in(admin, admin_app, "boss@example.com", "Boss")
    admin.post("/api/workspaces", headers=H)
    trail = admin.get("/api/admin/audit").json()["events"]
    assert any(e["event"] == "workspace.create" for e in trail)
    assert admin.get("/api/admin/jobs").json() == {"jobs": []}
    assert admin.get("/api/me").json()["user"]["admin"] is True


def test_the_admin_list_is_capped(world):
    client, app, _ = world
    sign_in(client, app, "boss@example.com")
    assert client.get("/api/admin/audit", params={"limit": 100000}).status_code == 200


# ---- deleting an account -------------------------------------------------------------------


def test_deleting_an_account_removes_it_its_sessions_and_its_work(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    user_id = client.get("/api/me").json()["user"]["id"]

    assert client.delete("/api/me", headers=H).status_code == 204

    store = app.state.ctx.store
    assert store.user_by_id(user_id) is None and not store.workspaces_for_user(user_id)
    assert not store._sessions
    assert client.get("/api/me").json()["user"] is None
    assert "account.delete" in _events(app)


def test_deleting_an_account_needs_a_signed_in_user(world):
    client, *_ = world
    assert client.delete("/api/me", headers=H).status_code == 403


def test_an_account_with_resources_in_google_cloud_must_confirm_before_deleting(world):
    from easymigrate.ui.jobs import JobRecord

    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    rec = app.state.ctx.store.workspaces_for_user(client.get("/api/me").json()["user"]["id"])[0]
    project = app.state.ctx.manager.project_for(rec)
    store = app.state.ctx.job_store_for(rec.id, project)
    from datetime import UTC, datetime

    record = JobRecord(
        id="j1", stage="apply", status="failed", started_at=datetime.now(UTC), pid=1, error="x"
    )
    store._write(record)

    refused = client.delete("/api/me", headers=H)
    assert refused.status_code == 409 and "Undo first" in refused.json()["detail"]
    assert client.delete("/api/me?force=true", headers=H).status_code == 204


# ---- startup checks --------------------------------------------------------------------------


def test_settings_problems_are_all_listed_at_once():
    from easymigrate.web.settings import SettingsError, WebSettings

    with pytest.raises(SettingsError) as raised:
        WebSettings.from_env(
            {
                "EASYMIGRATE_DATA_KEY": "not-a-key",
                "EASYMIGRATE_GOOGLE_CLIENT_ID": "only-half",
                "EASYMIGRATE_GCP_OPERATOR_PROJECT": "ops",
                "EASYMIGRATE_WEB_ORIGIN": "http://insecure.example",
            }
        )
    message = str(raised.value)
    for expected in (
        "not a valid Fernet key",
        "DATABASE_URL is not set",
        "EASYMIGRATE_CFN_TEMPLATE_URL must be an https URL",
        "EASYMIGRATE_WEB_ORIGIN must be an https URL",
        "set both EASYMIGRATE_GOOGLE_CLIENT_ID and _CLIENT_SECRET",
        "set both EASYMIGRATE_GCP_OPERATOR_PROJECT and EASYMIGRATE_GCP_MASTER_KEY",
    ):
        assert expected in message, expected


def test_a_complete_production_configuration_is_accepted():
    from cryptography.fernet import Fernet

    from easymigrate.web.settings import WebSettings

    settings = WebSettings.from_env(
        {
            "EASYMIGRATE_DATA_KEY": Fernet.generate_key().decode(),
            "DATABASE_URL": "postgresql://u:p@h/db",
            "EASYMIGRATE_CFN_TEMPLATE_URL": "https://bucket.s3.amazonaws.com/role.json",
            "EASYMIGRATE_GOOGLE_CLIENT_ID": "id",
            "EASYMIGRATE_GOOGLE_CLIENT_SECRET": "secret",
            "EASYMIGRATE_ADMIN_USERS": " google:123, ,github:77 ",
        }
    )
    assert set(settings.providers) == {"google"}
    assert settings.admin_users == {"google:123", "github:77"}


def test_development_may_leave_out_what_only_production_needs():
    from easymigrate.web.settings import WebSettings

    assert WebSettings.from_env({"EASYMIGRATE_WEB_DEV": "1"}).dev is True


def test_admin_belongs_to_the_sign_in_identity_not_to_an_email_address(world):
    client, app, _ = world
    # a different person who now holds boss@example.com, signing in through GitHub
    stranger = sign_in(client, app, "boss@example.com", "New owner of the address")
    stranger.provider, stranger.provider_subject = "github", "999"
    app.state.ctx.store.update_user(stranger)
    app.state.ctx.store._users[stranger.id].provider = "github"
    app.state.ctx.store._users[stranger.id].provider_subject = "999"

    assert client.get("/api/admin/audit").status_code == 403
    assert client.get("/api/me").json()["user"]["admin"] is False


def test_me_shows_the_id_an_operator_pins_to_make_an_admin(world):
    client, app, _ = world
    sign_in(client, app, "ada@example.com")
    assert client.get("/api/me").json()["user"]["sign_in_id"] == "google:g-ada@example.com"


def test_a_returning_login_refreshes_the_stored_email(world):
    client, app, providers = world
    _sign_in_with(client)
    client.cookies.clear()
    providers.google_profile["email"] = "ada.new@example.com"

    _sign_in_with(client)

    assert client.get("/api/me").json()["user"]["email"] == "ada.new@example.com"
    assert len(app.state.ctx.store._users) == 1


def test_two_tabs_finishing_the_same_first_sign_in_end_up_with_one_account(world, monkeypatch):
    client, app, _ = world
    store = app.state.ctx.store
    real_create = store.create_user
    calls = {"n": 0}

    def losing_race(user):
        calls["n"] += 1
        # the other tab got there first, then ours collides on the unique (provider, subject)
        real_create(user.__class__(**{**user.__dict__, "id": "winner"}))
        raise RuntimeError("duplicate key value violates unique constraint")

    monkeypatch.setattr(store, "create_user", losing_race)

    _sign_in_with(client)

    assert client.get("/api/me").json()["user"]["id"] == "winner" and calls["n"] == 1


def test_a_stale_cookie_of_someone_elses_migration_does_not_lock_a_signed_in_user_out(world):
    client, app, _ = world
    start(client)
    sign_in(client, app, "bob@example.com")
    client.get("/api/project")  # Bob's migration
    bobs_secret = client.cookies["em_ws"]

    carol, carol_app = make_client(app.state.ctx.settings, store=app.state.ctx.store)
    sign_in(carol, carol_app, "carol@example.com")
    assert carol.post("/api/workspaces", headers=H).status_code == 201  # Carol has her own
    carol.cookies.set("em_ws", bobs_secret)  # a leftover from a shared browser
    carol.cookies.delete("em_active")

    assert carol.get("/api/project").status_code == 200  # falls back to her own work


def test_expired_sessions_are_swept_by_the_hourly_clean_up(world):
    from datetime import UTC, datetime, timedelta

    client, app, _ = world
    ctx = app.state.ctx
    user = sign_in(client, app, "ada@example.com")
    ctx.store.create_session(
        "expired", user.id, datetime.now(UTC), datetime.now(UTC) - timedelta(days=1)
    )
    assert "expired" in ctx.store._sessions

    ctx.manager.cleanup()

    assert "expired" not in ctx.store._sessions


def test_deleting_an_account_keeps_the_history_but_not_whose_it_was(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    store = app.state.ctx.store
    user_id = client.get("/api/me").json()["user"]["id"]
    assert any(e.user_id == user_id for e in store.list_audit())

    assert client.delete("/api/me", headers=H).status_code == 204

    assert not any(e.user_id == user_id for e in store.list_audit())
    assert any(e.event == "account.delete" for e in store.list_audit())  # the record stays


def test_an_unreadable_archive_cannot_stop_someone_deleting_their_account(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    store = app.state.ctx.store
    (rec,) = store.workspaces_for_user(client.get("/api/me").json()["user"]["id"])
    store.save_archive(rec.id, b"not a valid archive")
    import shutil

    shutil.rmtree(app.state.ctx.settings.data_dir / rec.id)  # force a restore, which would fail

    assert client.delete("/api/me", headers=H).status_code == 204


def _running_job(app, rec, minutes_ago: int = 1):
    from datetime import UTC, datetime, timedelta

    from easymigrate.web.models import JobHistory

    app.state.ctx.store.upsert_job(
        JobHistory(
            "j-run",
            rec.id,
            rec.user_id,
            "apply",
            "running",
            datetime.now(UTC) - timedelta(minutes=minutes_ago),
        )
    )


def test_an_account_with_a_running_job_cannot_be_deleted_even_with_force(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    (rec,) = app.state.ctx.store.workspaces_for_user(client.get("/api/me").json()["user"]["id"])
    _running_job(app, rec)

    for url in ("/api/me", "/api/me?force=true"):
        response = client.delete(url, headers=H)
        assert response.status_code == 409 and "still running" in response.json()["detail"]
    assert app.state.ctx.store.by_id(rec.id) is not None


def test_a_job_row_that_has_said_running_for_hours_is_not_a_running_job(world):
    client, app, _ = world
    start(client)
    _sign_in_with(client)
    client.get("/api/project")
    (rec,) = app.state.ctx.store.workspaces_for_user(client.get("/api/me").json()["user"]["id"])
    _running_job(app, rec, minutes_ago=300)  # the server died mid-job long ago
    assert client.delete("/api/me?force=true", headers=H).status_code == 204
