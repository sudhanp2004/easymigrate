"""Seeing how the site is used: the page-view beacon and the admin summary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from easymigrate.web.models import AuditEvent, JobHistory
from tests.web.conftest import make_settings
from tests.web.helpers import H, make_client, sign_in


@pytest.fixture
def world(tmp_path):
    settings = make_settings(tmp_path, admin_users=frozenset({"google:g-boss@example.com"}))
    client, app = make_client(settings)
    return client, app


def _views(app):
    return [e for e in app.state.ctx.store.list_audit(100) if e.event == "page.view"]


def test_a_page_view_is_kept_with_where_the_visitor_came_from(world):
    client, app = world
    response = client.post(
        "/api/track",
        headers=H,
        json={"page": "guide", "referrer": "www.reddit.com", "source": "r-aws"},
    )
    assert response.status_code == 204
    (view,) = _views(app)
    assert view.detail == {"page": "guide", "referrer": "www.reddit.com", "source": "r-aws"}
    assert view.ip_hash and view.user_id is None


def test_an_unknown_page_or_a_messy_referrer_is_not_kept_as_given(world):
    client, app = world
    client.post("/api/track", headers=H, json={"page": "../../etc/passwd"})
    client.post(
        "/api/track",
        headers=H,
        json={"page": "home", "referrer": "https://evil.example/x?y=<script>", "source": "a b"},
    )
    (view,) = _views(app)
    assert view.detail == {"page": "home", "referrer": None, "source": None}


def test_a_signed_in_visitors_views_carry_their_account(world):
    client, app = world
    user = sign_in(client, app, "ada@example.com")
    client.post("/api/track", headers=H, json={"page": "connect"})
    assert _views(app)[0].user_id == user.id


def test_one_visitor_cannot_flood_the_table(world, monkeypatch):
    client, app = world
    monkeypatch.setattr("easymigrate.web.api_usage.VIEWS_PER_HOUR", 3)
    for _ in range(6):
        assert client.post("/api/track", headers=H, json={"page": "home"}).status_code == 204
    assert len(_views(app)) == 3


def test_stats_are_for_admins_only(world):
    client, app = world
    assert client.get("/api/admin/stats").status_code == 403
    sign_in(client, app, "ada@example.com")
    assert client.get("/api/admin/stats").status_code == 403


def test_stats_tell_the_story_of_the_funnel(world):
    client, app = world
    store = app.state.ctx.store
    now = datetime.now(UTC)

    def event(name, ip, ws=None, **detail):
        store.add_audit(AuditEvent(at=now, event=name, workspace_id=ws, ip_hash=ip, detail=detail))

    event("page.view", "ip1", page="home", referrer="www.reddit.com")
    event("page.view", "ip1", page="connect", referrer="www.reddit.com")
    event("page.view", "ip2", page="home", source="newsletter")
    event("aws.connect", "ip1", "w1")
    event("scan.start", "ip1", "w1", region="us-east-1")
    event(
        "scan.finish", "ip1", "w1", status="succeeded", services=["ec2", "rds"], region="us-east-1"
    )
    event("download", "ip1", "w1")
    store.upsert_job(JobHistory("j1", "w1", None, "scan", "succeeded", now, now))
    store.upsert_job(JobHistory("j2", "w1", None, "apply", "failed", now, now))
    # an old event outside the window
    store.add_audit(AuditEvent(at=now - timedelta(days=90), event="page.view", ip_hash="old"))

    boss = sign_in(client, app, "boss@example.com")
    assert boss.provider_subject == "g-boss@example.com"
    data = client.get("/api/admin/stats?days=30").json()

    assert data["totals"]["visitors"] == 2 and data["totals"]["page_views"] == 3
    assert {f["step"]: f["count"] for f in data["funnel"]} == {
        "visited the site": 2,
        "connected AWS": 1,
        "started a scan": 1,
        "downloaded the report": 1,
        "connected Google Cloud": 0,
        "moved things to Google Cloud": 1,
    }
    assert {s["name"]: s["visitors"] for s in data["sources"]} == {
        "www.reddit.com": 1,
        "newsletter": 1,
    }
    assert data["scanned_services"] == {"ec2": 1, "rds": 1}
    assert data["scan_regions"] == {"us-east-1": 1}
    assert data["jobs"] == {"apply": {"failed": 1}, "scan": {"succeeded": 1}}
    assert data["pages"] == {"home": 2, "connect": 1}
    assert [a["email"] for a in data["accounts"]] == ["boss@example.com"]
    assert "provider_subject" not in data["accounts"][0]
    assert data["daily"][-1]["visitors"] == 2
