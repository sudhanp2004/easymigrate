"""How the site is used: a page-view beacon for the front end, and the summary an admin reads.

Nothing here identifies a visitor beyond what the audit trail already holds (a scrambled network
address, and the account when signed in). A page view carries the page name and, at most, the
site that sent the visitor (host only) and an `?utm_source=` tag: no paths, no query strings.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from easymigrate.web import audit
from easymigrate.web.deps import Admin, Ctx, OptUser, client_ip
from easymigrate.web.models import AuditEvent, JobHistory, User

router = APIRouter()

PAGES = frozenset(
    {
        "home",
        "guide",
        "privacy",
        "connect",
        "scan",
        "review",
        "decisions",
        "finish",
        "download",
        "transfer",
        "migrations",
        "report",
    }
)
VIEWS_PER_HOUR = 600  # per visitor; a bot past this is dropped quietly
MAX_EVENTS = 50_000
MAX_DAYS = 365
_HOST = re.compile(r"^[a-z0-9][a-z0-9.-]{0,98}$")
_TAG = re.compile(r"^[a-z0-9_.-]{1,40}$")


class Visit(BaseModel):
    page: str
    referrer: str | None = None  # the site that sent them: a host name only
    source: str | None = None  # ?utm_source= / ?ref= on the link they followed


def _clean(value: str | None, pattern: re.Pattern[str]) -> str | None:
    value = (value or "").strip().lower()
    return value if pattern.match(value) else None


@router.post("/api/track", status_code=204)
def track(request: Request, ctx: Ctx, user: OptUser, visit: Visit) -> Response:
    key = audit.ip_hash(client_ip(request), ctx.settings.data_key)
    if visit.page in PAGES and ctx.store.hit(f"view:{key}", 3600, VIEWS_PER_HOUR):
        audit.record(
            ctx,
            request,
            "page.view",
            user=user,
            page=visit.page,
            referrer=_clean(visit.referrer, _HOST),
            source=_clean(visit.source, _TAG),
        )
    return Response(status_code=204)


# --- the summary ------------------------------------------------------------------------------

# funnel step -> the audit event that marks it (counted once per workspace)
_FUNNEL = (
    ("connected AWS", "aws.connect"),
    ("started a scan", "scan.start"),
    ("downloaded the report", "download"),
    ("connected Google Cloud", "gcp.connect"),
)


def summarize(
    events: list[AuditEvent],
    jobs: list[JobHistory],
    users: list[User],
    now: datetime,
    since: datetime,
) -> dict[str, Any]:
    views = [e for e in events if e.event == "page.view"]
    visitors = {e.ip_hash for e in views if e.ip_hash}
    by_event = Counter(e.event for e in events)

    daily: dict[str, dict[str, set[str] | int]] = defaultdict(
        lambda: {"visitors": set(), "page_views": 0, "scans": 0, "sign_ins": 0}
    )
    for e in events:
        day = e.at.astimezone(UTC).date().isoformat()
        row = daily[day]
        if e.event == "page.view":
            row["page_views"] = int(row["page_views"]) + 1  # type: ignore[arg-type]
            if e.ip_hash:
                row["visitors"].add(e.ip_hash)  # type: ignore[union-attr]
        elif e.event == "scan.start":
            row["scans"] = int(row["scans"]) + 1  # type: ignore[arg-type]
        elif e.event == "login":
            row["sign_ins"] = int(row["sign_ins"]) + 1  # type: ignore[arg-type]

    funnel = [{"step": "visited the site", "count": len(visitors)}]
    for label, event in _FUNNEL:
        funnel.append(
            {
                "step": label,
                "count": len(
                    {e.workspace_id for e in events if e.event == event and e.workspace_id}
                ),
            }
        )
    applied = {j.workspace_id for j in jobs if j.stage == "apply"}
    funnel.append({"step": "moved things to Google Cloud", "count": len(applied)})

    job_table: dict[str, Counter[str]] = defaultdict(Counter)
    for j in jobs:
        job_table[j.stage][j.status] += 1

    sources: dict[str, set[str]] = defaultdict(set)
    for e in views:
        name = e.detail.get("source") or e.detail.get("referrer")
        if name and e.ip_hash:
            sources[str(name)].add(e.ip_hash)

    services = Counter(
        s
        for e in events
        if e.event == "scan.finish" and e.detail.get("status") == "succeeded"
        for s in e.detail.get("services", [])
    )
    regions = Counter(str(e.detail.get("region")) for e in events if e.event == "scan.start")
    workspaces_by_user = Counter(
        e.user_id for e in events if e.event == "workspace.create" and e.user_id
    )

    return {
        "from": since.isoformat(),
        "to": now.isoformat(),
        "totals": {
            "accounts": len(users),
            "new_accounts": sum(1 for u in users if u.created_at >= since),
            "visitors": len(visitors),
            "page_views": len(views),
            "sign_ins": by_event["login"],
            "failed_sign_ins": by_event["login.failed"],
        },
        "funnel": funnel,
        "daily": [
            {
                "day": day,
                "visitors": len(row["visitors"]),  # type: ignore[arg-type]
                "page_views": row["page_views"],
                "scans": row["scans"],
                "sign_ins": row["sign_ins"],
            }
            for day, row in sorted(daily.items())
        ],
        "pages": dict(Counter(str(e.detail.get("page")) for e in views).most_common()),
        "sources": [
            {"name": name, "visitors": len(ips)}
            for name, ips in sorted(sources.items(), key=lambda kv: -len(kv[1]))[:20]
        ],
        "events": dict(by_event.most_common()),
        "jobs": {stage: dict(counts) for stage, counts in sorted(job_table.items())},
        "scanned_services": dict(services.most_common(20)),
        "scan_regions": dict(regions.most_common(20)),
        "accounts": [
            {
                **{k: v for k, v in asdict(u).items() if k != "provider_subject"},
                "migrations_started": workspaces_by_user[u.id],
            }
            for u in users[:100]
        ],
    }


@router.get("/api/admin/stats")
def stats(ctx: Ctx, admin: Admin, days: int = 30) -> dict[str, Any]:
    now = datetime.now(UTC)
    since = now - timedelta(days=min(max(days, 1), MAX_DAYS))
    return summarize(
        ctx.store.list_audit(MAX_EVENTS, since=since),
        ctx.store.list_jobs(MAX_EVENTS, since=since),
        ctx.store.list_users(),
        now,
        since,
    )
