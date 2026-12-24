"""Hosted transfer: connect the visitor's Google Cloud project, plan, apply, look, destroy.

Every job runs the same pipeline functions as the CLI, with a per-session GCP target and an
OpenTofu whose environment holds only a short-lived token for that session's account.
Design: docs/superpowers/specs/2026-12-08-hosted-transfer-design.md.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from easymigrate.core import pipeline, registry
from easymigrate.core.errors import Declined, EasyMigrateError, NotReady
from easymigrate.core.project import Project, StageInputMissing
from easymigrate.ir.base import StrictModel
from easymigrate.ui.jobs import JobAlreadyRunning, JobRecord, JobStore
from easymigrate.ui.routes.stages import plan_fingerprint
from easymigrate.web import audit
from easymigrate.web.context import AppContext
from easymigrate.web.deps import Ctx, Jobs, OptUser, Proj, Ws, client_ip
from easymigrate.web.models import JobHistory
from easymigrate.web.store import WorkspaceRecord
from easymigrate.web.workspaces import KILLED_MARKER, WorkspaceManager

log = logging.getLogger("easymigrate.web")

GCP_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
GCP_REGION = re.compile(r"^[a-z]+-[a-z]+\d{1,2}$")
PREVIEW_FILE = "destroy_preview.json"
PLANS_PER_DAY = 10
APPLIES_PER_DAY = 10
INSPECTS_PER_DAY = 30
DESTROYS_PER_DAY = 30
CONNECTS_PER_DAY = 20
# Without an account a new workspace is one cookie away, so the limits that matter are per
# visitor address and per site, which a fresh workspace does not reset. Each connect holds one
# Google service account (the operator project has a quota), so the site-wide cap is low and
# applies to visitors without an account only; accounts keep their own room.
CONNECTS_PER_IP_PER_DAY = 5
ANON_CONNECTS_PER_DAY = 60
HEAVY_JOBS_PER_IP_PER_HOUR = 12
# Destroying is never starved by new work: it has a budget of its own.
DESTROYS_PER_HOUR_SITE = 120
TESTS_PER_DAY = 100
# Across the whole server: one visitor must not keep the single heavy slot busy by
# cycling jobs, and nobody can start unbounded cloud work on our host.
HEAVY_JOBS_PER_HOUR = 120
# Below the heavy slot's 90-minute lifetime, so two jobs never overlap on one instance.
TOFU_TIMEOUT_S = 75 * 60
_PLAN_TEXT_LIMIT = 20000
_OFF = "Transfer to Google Cloud is not switched on for this server yet."


_AWS_ONLY = (
    "Services from Render need their images built first, so EasyMigrate can't create them for you "
    "yet. Download the Terraform instead: its README has the exact commands."
)


class ConnectRequest(StrictModel):
    gcp_project: str


class PlanRequest(StrictModel):
    gcp_region: str | None = None
    db_passwords: dict[str, str] = {}


class ApplyRequest(StrictModel):
    plan_fingerprint: str


class DestroyRequest(StrictModel):
    addresses: list[str]
    remove_protection: bool = False
    delete_state_bucket: bool = False


def _plugin_dir(manager: WorkspaceManager):
    return manager.settings.data_dir / "_plugins"


def _gcp_commands(project: str, email: str, roles: list[str], services: list[str]) -> dict:
    grant = "\n".join(
        f"gcloud projects add-iam-policy-binding {project} "
        f"--member=serviceAccount:{email} --role={role} --condition=None"
        for role in roles
    )
    return {
        "enable_command": f"gcloud services enable {' '.join(services)} --project {project}",
        "grant_command": grant,
    }


def _services_needed(project: Project) -> set[str] | None:
    try:
        return pipeline.gcp_services_needed(project)
    except (NotReady, EasyMigrateError, StageInputMissing):
        return None


_PLAN_LINE = re.compile(
    r"^\s*# (\S+) (?:will be|must be) (created|updated in-place|destroyed|replaced)", re.MULTILINE
)


def _plan_resources(text: str) -> list[dict[str, str]]:
    """Every resource the plan touches, with what happens to it (the summary's own list leaves
    out plain creates)."""
    return [{"address": a, "action": act} for a, act in _PLAN_LINE.findall(text)]


def _plan_view(project: Project) -> dict | None:
    if not (
        project.plan_summary_path.exists()
        and project.plan_lock_path.exists()
        and project.tfplan_path.exists()
    ):
        return None
    summary = pipeline.load_plan_summary(project)
    target = project.load_config().target
    full = ""
    if summary.plan_text_path.exists():
        full = summary.plan_text_path.read_text(encoding="utf-8")
    text = full[-_PLAN_TEXT_LIMIT:]
    return {
        "add": summary.add,
        "change": summary.change,
        "destroy": summary.destroy,
        "changed_or_destroyed": summary.changed_or_destroyed,
        "resources": _plan_resources(full),
        "findings": [f.model_dump(mode="json") for f in summary.findings],
        "fingerprint": plan_fingerprint(project),
        "gcp_project": target.project if target else None,
        "gcp_region": target.region if target else None,
        "plan_text": text,
    }


def _applied(store: JobStore) -> bool:
    applied = store.last_succeeded("apply")
    if applied is None:
        return False
    destroyed = store.last_succeeded("destroy")
    return destroyed is None or applied > destroyed


def has_resources(store: JobStore) -> bool:
    """True when something may exist in the visitor's project: an apply was attempted (it can
    fail halfway, leaving resources) and no destroy has succeeded since."""
    attempt = store.last_attempt("apply")
    if attempt is None:
        return False
    destroyed = store.last_succeeded("destroy")
    return destroyed is None or attempt > destroyed


RUNNING_FRESH = timedelta(minutes=90)  # the heavy slot's lifetime: older "running" rows are dead


def history_has_resources(jobs: list[JobHistory]) -> bool:
    """`has_resources`, answered from the job history in the database (no archive to restore):
    an apply was attempted and no destroy has finished successfully since."""
    attempts = [j.started_at for j in jobs if j.stage == "apply"]
    if not attempts:
        return False
    destroyed = [
        j.finished_at
        for j in jobs
        if j.stage == "destroy" and j.status == "succeeded" and j.finished_at
    ]
    return not destroyed or max(attempts) > max(destroyed)


def history_has_running(jobs: list[JobHistory], now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return any(j.status == "running" and now - j.started_at < RUNNING_FRESH for j in jobs)


def _preview(project: Project) -> dict | None:
    path = project.dir / PREVIEW_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


_ORPHAN_HINT = (
    "If this follows a lost connection, a resource may exist in Google Cloud that EasyMigrate has "
    "no record of. Delete that one resource in the Google Cloud console."
)
_ORPHAN_MARKERS = ("resourceInUseByAnotherResource", "alreadyExists", "already exists")
_TRANSIENT = ("client connection lost", "connection reset by peer", "unexpected EOF")
_RETRY_PAUSE_S = 3.0
_DESTROY_ATTEMPTS = 3
_CLI_ADVICE = re.compile(r"^.*`easymigrate [a-z ]+`.*$\n?", re.MULTILINE)


def _in_plain_words(exc: EasyMigrateError, next_step: str) -> EasyMigrateError:
    """The pipeline's errors end with command-line advice; the site says the same in words,
    and explains the one failure a lost connection can cause (a resource created but never
    recorded, which then blocks a retry or a delete)."""
    text = _CLI_ADVICE.sub("", str(exc)).rstrip()
    if any(marker in text for marker in _ORPHAN_MARKERS):
        text += f"\n\n{_ORPHAN_HINT} {next_step}"
    else:
        text += f"\n\n{next_step}"
    return EasyMigrateError(text)


def _retry_lost_connection(run: Callable[[], Any], say: Callable[[str], None]) -> Any:
    """Run a destroy again when the connection to Google Cloud drops. Safe because destroying
    what is already gone is a no-op; applying is not retried this way (a create whose answer
    was lost already exists, and needs the visitor's attention)."""
    for attempt in range(1, _DESTROY_ATTEMPTS + 1):
        try:
            return run()
        except Declined:
            raise
        except EasyMigrateError as exc:
            if attempt == _DESTROY_ATTEMPTS or not any(m in str(exc) for m in _TRANSIENT):
                raise
            retries = _DESTROY_ATTEMPTS - 1
            say(f"Lost the connection to Google Cloud; trying again ({attempt}/{retries})")
            time.sleep(_RETRY_PAUSE_S)


def _with_unlock(project: Project, tofu: Any, run: Callable[[], Any]) -> Any:
    """Run `run`; if a killed earlier job left the state lock behind (the restore marked one
    killed), release that lock once and run again."""
    marker = project.dir / KILLED_MARKER
    try:
        result = run()
    except EasyMigrateError as exc:
        lock_id = registry.stale_lock_id(str(exc))
        if not (lock_id and marker.exists()):
            raise
        tofu.force_unlock(lock_id)
        marker.unlink(missing_ok=True)
        result = run()
    marker.unlink(missing_ok=True)
    return result


router = APIRouter()


def _need_operator(ctx: AppContext) -> Any:
    if ctx.operator is None:
        raise HTTPException(status_code=503, detail=_OFF)
    return ctx.operator


def _need_connected(rec: WorkspaceRecord) -> str:
    if not (rec.gcp_project and rec.gcp_sa):
        raise HTTPException(status_code=400, detail="Connect Google Cloud first.")
    return rec.gcp_project


def _password_ids(project: Project) -> list[str]:
    """IR ids of the databases that need a password (asked for before the plan)."""
    if not project.ir_path.exists():
        return []
    try:
        doc = project.read_ir(project.ir_path, produced_by="analyze")
    except Exception:  # noqa: BLE001 - the page then simply asks for none
        return []
    return sorted(registry.database_password_variables(doc))


def _state_for(ctx: AppContext, rec: WorkspaceRecord, project: Project, store: JobStore) -> dict:
    services = _services_needed(project)
    gcp = None
    if rec.gcp_project and rec.gcp_sa:
        commands = _gcp_commands(
            rec.gcp_project,
            rec.gcp_sa,
            registry.roles_for(services or set()),
            registry.services_to_enable(services or set()),
        )
        gcp = {"project": rec.gcp_project, "sa_email": rec.gcp_sa, **commands}
    return {
        "enabled": ctx.operator is not None and project.source_cloud() == "aws",
        "source": project.source_cloud(),
        "gcp": gcp,
        "gcp_region": rec.gcp_region,
        "plan": _plan_view(project),
        "applied": _applied(store),
        "has_resources": has_resources(store),
        "preview": _preview(project),
        "database_variables": _password_ids(project),
    }


def _start_job(
    request: Request,
    ctx: AppContext,
    rec: WorkspaceRecord,
    project: Project,
    store: JobStore,
    stage: str,
    work: Callable[[Callable[[str], None], Any, Any], None],
) -> JobRecord:
    """Start a heavy (OpenTofu) job: one at a time per instance, capped across the server,
    run with a session token and a timeout, archived when it ends."""
    operator = _need_operator(ctx)
    gcp_project = _need_connected(rec)
    if stage in ("plan", "apply") and project.source_cloud() != "aws":
        raise HTTPException(status_code=409, detail=_AWS_ONLY)
    if store.active() is not None:
        raise HTTPException(status_code=409, detail="A job is already running.")
    # Take the slot first, so a request that is turned away never spends anyone's budget.
    if not ctx.heavy.acquire(rec.id):
        raise HTTPException(
            status_code=503,
            detail="EasyMigrate is busy building for someone else. Try again in a minute.",
        )
    try:
        _spend_heavy_budget(request, ctx, stage)
    except BaseException:
        ctx.heavy.release(rec.id)
        raise

    def run(stream: Callable[[str], None]) -> None:
        session = operator.session(rec.id, gcp_project)
        tofu = registry.new_tofu(
            registry.ensure_tofu(),
            project.terraform_dir,
            session.tofu_env(_plugin_dir(ctx.manager)),
            timeout_s=TOFU_TIMEOUT_S,
        )
        work(stream, session, tofu)

    def finished(record: JobRecord) -> None:
        ctx.heavy.release(rec.id)
        try:
            ctx.manager.commit(rec)
        except Exception as exc:  # noqa: BLE001 - shown to the visitor instead
            log.warning("could not keep %s for workspace %s: %s", stage, rec.ws8, exc)
            store.mark_failed(record.id, str(exc))

    try:
        return store.start(stage, run, on_finish=finished)
    except JobAlreadyRunning:
        ctx.heavy.release(rec.id)
        raise HTTPException(status_code=409, detail="A job is already running.") from None
    except BaseException:
        ctx.heavy.release(rec.id)
        raise


def _spend_heavy_budget(request: Request, ctx: AppContext, stage: str) -> None:
    ip = audit.ip_hash(client_ip(request), ctx.settings.data_key)
    if not ctx.store.hit(f"heavy:ip:{ip}", 3600, HEAVY_JOBS_PER_IP_PER_HOUR):
        raise HTTPException(
            status_code=429, detail="Too many jobs from your network this hour. Try again later."
        )
    site, cap = ("heavy:site", HEAVY_JOBS_PER_HOUR)
    if stage == "destroy":
        site, cap = ("heavy:site-destroy", DESTROYS_PER_HOUR_SITE)
    if not ctx.store.hit(site, 3600, cap):
        raise HTTPException(
            status_code=503,
            detail="EasyMigrate is very busy right now. Try again in a little while.",
        )


@router.get("/api/transfer")
def get_transfer(rec: Ws, project: Proj, store: Jobs, ctx: Ctx, user: OptUser) -> dict:
    return {**_state_for(ctx, rec, project, store), "signed_in": user is not None}


def _spend_connect_budget(request: Request, ctx: AppContext, user: Any) -> None:
    ip = audit.ip_hash(client_ip(request), ctx.settings.data_key)
    if not ctx.store.hit(f"gcp-connect:ip:{ip}", 86400, CONNECTS_PER_IP_PER_DAY):
        raise HTTPException(
            status_code=429, detail="Too many attempts from your network today. Try tomorrow."
        )
    if user is None and not ctx.store.hit("gcp-connect:anon-site", 86400, ANON_CONNECTS_PER_DAY):
        raise HTTPException(
            status_code=503,
            detail=(
                "Moving things without an account is very busy today. "
                "Try again tomorrow, or sign in."
            ),
        )


@router.post("/api/transfer/connect")
def connect(
    body: ConnectRequest,
    request: Request,
    user: OptUser,
    rec: Ws,
    project: Proj,
    store: Jobs,
    ctx: Ctx,
) -> dict:
    operator = _need_operator(ctx)
    if store.active() is not None:
        raise HTTPException(status_code=409, detail="A job is running. Wait for it to finish.")
    if project.load_config().source is None:
        raise HTTPException(status_code=400, detail="Scan your AWS account first.")
    if project.source_cloud() != "aws":
        raise HTTPException(status_code=409, detail=_AWS_ONLY)
    if not ctx.store.hit(f"gcp-connect:{rec.id}", 86400, CONNECTS_PER_DAY):
        raise HTTPException(status_code=429, detail="Too many attempts today. Try tomorrow.")
    gcp_project = body.gcp_project.strip()
    if not GCP_PROJECT.match(gcp_project):
        raise HTTPException(
            status_code=400,
            detail=(
                "That isn't a valid Google Cloud project ID: 6–30 lowercase letters, digits "
                "or hyphens, starting with a letter. It is the ID, not the display name."
            ),
        )
    if has_resources(store) and rec.gcp_project and gcp_project != rec.gcp_project:
        raise HTTPException(
            status_code=409,
            detail="Destroy what was created in the old project before changing it.",
        )
    if rec.gcp_sa is None:  # only a new access account spends the shared budgets
        _spend_connect_budget(request, ctx, user)
    try:
        rec.gcp_sa = operator.ensure_service_account(rec.id)
    except registry.GcpAccessError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    rec.gcp_project = gcp_project
    ctx.store.update(rec)
    audit.record(ctx, request, "gcp.connect", user=user, rec=rec, project=gcp_project)
    return _state_for(ctx, rec, project, store)


@router.post("/api/transfer/test")
def test_access(user: OptUser, rec: Ws, project: Proj, ctx: Ctx) -> dict:
    operator = _need_operator(ctx)
    gcp_project = _need_connected(rec)
    if not ctx.store.hit(f"gcp-test:{rec.id}", 86400, TESTS_PER_DAY):
        raise HTTPException(status_code=429, detail="Too many checks today. Try tomorrow.")
    try:
        session = operator.session(rec.id, gcp_project)
        missing = session.missing_roles(_services_needed(project) or set())
    except registry.GcpAccessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"ok": not missing, "missing_roles": missing}


@router.post("/api/transfer/disconnect")
def disconnect(
    request: Request, user: OptUser, rec: Ws, project: Proj, store: Jobs, ctx: Ctx
) -> dict:
    operator = _need_operator(ctx)
    if store.active() is not None:
        raise HTTPException(status_code=409, detail="A job is running. Wait for it to finish.")
    if has_resources(store):
        raise HTTPException(
            status_code=409,
            detail=(
                "Destroy what was created first. Disconnecting would remove the button "
                "that deletes it."
            ),
        )
    try:
        operator.delete_service_account(rec.id)
    except registry.GcpAccessError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    audit.record(ctx, request, "gcp.disconnect", user=user, rec=rec, project=rec.gcp_project)
    rec.gcp_project = rec.gcp_sa = rec.gcp_region = None
    ctx.store.update(rec)
    return _state_for(ctx, rec, project, store)


@router.post("/api/transfer/plan", status_code=202)
def start_plan(
    body: PlanRequest,
    request: Request,
    user: OptUser,
    rec: Ws,
    project: Proj,
    store: Jobs,
    ctx: Ctx,
) -> JobRecord:
    _need_operator(ctx)
    gcp_project = _need_connected(rec)
    region = (body.gcp_region or "").strip() or None
    if region is not None and not GCP_REGION.match(region):
        raise HTTPException(status_code=400, detail="That isn't a Google Cloud region name.")
    if not ctx.store.hit(f"plan:{rec.id}", 86400, PLANS_PER_DAY):
        raise HTTPException(
            status_code=429, detail="You've reached today's limit of plans. Try tomorrow."
        )

    def work(stream: Callable[[str], None], session: Any, tofu: Any) -> None:
        _with_unlock(
            project,
            tofu,
            lambda: pipeline.plan(
                project,
                gcp_project=gcp_project,
                gcp_region=region,
                confirm_bucket=lambda _name: True,
                db_passwords=body.db_passwords,
                ask_password=None,
                tofu=tofu,
                gcp=session.target,
                stream=stream,
            ),
        )
        target = project.load_config().target
        rec.gcp_region = target.region if target else region
        ctx.store.update(rec)

    job = _start_job(request, ctx, rec, project, store, "plan", work)
    audit.record(ctx, request, "plan.start", user=user, rec=rec, region=region, job=job.id)
    return job


@router.post("/api/transfer/apply", status_code=202)
def start_apply(
    body: ApplyRequest,
    request: Request,
    user: OptUser,
    rec: Ws,
    project: Proj,
    store: Jobs,
    ctx: Ctx,
) -> JobRecord:
    _need_operator(ctx)
    _need_connected(rec)
    current = plan_fingerprint(project)
    if current is None or current != body.plan_fingerprint:
        raise HTTPException(
            status_code=409, detail="The plan changed since you reviewed it. Plan again."
        )
    planned_for = project.load_config().target
    if planned_for is None or planned_for.project != rec.gcp_project:
        raise HTTPException(
            status_code=409, detail="This plan was made for another project. Plan again."
        )
    if not ctx.store.hit(f"apply:{rec.id}", 86400, APPLIES_PER_DAY):
        raise HTTPException(
            status_code=429, detail="You've reached today's limit of applies. Try tomorrow."
        )

    def work(stream: Callable[[str], None], session: Any, tofu: Any) -> None:
        target = project.load_config().target
        assert target is not None  # checked above
        bucket = pipeline.state_bucket_name(target.project)

        def run() -> None:
            # `.terraform/` is not archived, so a restored workspace must init first.
            tofu.init(backend_config={"bucket": bucket, "prefix": "easymigrate"})
            pipeline.apply(project, confirm=lambda _summary: True, stream=stream, tofu=tofu)

        try:
            _with_unlock(project, tofu, run)
        except EasyMigrateError as exc:
            raise _in_plain_words(exc, "Make the plan again, then create again.") from exc
        finally:
            # An attempt consumes the plan whatever came of it: the saved plan holds the
            # database passwords in plain text, and after a partial apply it is stale anyway.
            for leftover in (project.secrets_path, project.tfplan_path, project.plan_lock_path):
                leftover.unlink(missing_ok=True)

    job = _start_job(request, ctx, rec, project, store, "apply", work)
    audit.record(
        ctx, request, "apply.start", user=user, rec=rec, project=rec.gcp_project, job=job.id
    )
    return job


@router.post("/api/transfer/inspect", status_code=202)
def start_inspect(
    request: Request, user: OptUser, rec: Ws, project: Proj, store: Jobs, ctx: Ctx
) -> JobRecord:
    """Read what is in the Terraform state, for the destroy confirmation."""
    if not ctx.store.hit(f"inspect:{rec.id}", 86400, INSPECTS_PER_DAY):
        raise HTTPException(status_code=429, detail="Too many looks today. Try tomorrow.")

    def work(stream: Callable[[str], None], session: Any, tofu: Any) -> None:
        seen: dict[str, Any] = {}

        def confirm(summary: Any) -> bool:
            seen["summary"] = summary
            return False

        try:
            _with_unlock(
                project,
                tofu,
                lambda: pipeline.destroy(
                    project,
                    confirm=confirm,
                    stream=stream,
                    remove_protection=True,
                    tofu=tofu,
                    gcp=session.target,
                ),
            )
        except Declined:
            pass  # asking, not destroying: confirm() above said no on purpose
        summary = seen.get("summary")
        project.write_json(
            project.dir / PREVIEW_FILE,
            {
                "gcp_project": rec.gcp_project,
                "addresses": list(summary.addresses) if summary else [],
                "protected": list(summary.protected) if summary else [],
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        )

    job = _start_job(request, ctx, rec, project, store, "inspect", work)
    audit.record(ctx, request, "inspect.start", user=user, rec=rec, job=job.id)
    return job


@router.post("/api/transfer/destroy", status_code=202)
def start_destroy(
    body: DestroyRequest,
    request: Request,
    user: OptUser,
    rec: Ws,
    project: Proj,
    store: Jobs,
    ctx: Ctx,
) -> JobRecord:
    approved = sorted(body.addresses)
    if not approved:
        raise HTTPException(status_code=400, detail="Nothing was selected to destroy.")
    if not ctx.store.hit(f"destroy:{rec.id}", 86400, DESTROYS_PER_DAY):
        raise HTTPException(status_code=429, detail="Too many attempts today. Try tomorrow.")

    def work(stream: Callable[[str], None], session: Any, tofu: Any) -> None:
        confirmed = {"yes": False}

        def confirm(summary: Any) -> bool:
            # Everything still in the state must be on the list the visitor saw. Fewer is
            # fine: a retry after a lost connection finds some already gone.
            if not set(summary.addresses) <= set(approved):
                raise EasyMigrateError(
                    "What exists in Google Cloud changed since you looked. "
                    "Check again before destroying."
                )
            confirmed["yes"] = True
            return True

        pipeline.ensure_password_placeholders(project)
        try:
            _retry_lost_connection(
                lambda: _with_unlock(
                    project,
                    tofu,
                    lambda: pipeline.destroy(
                        project,
                        confirm=confirm,
                        stream=stream,
                        remove_protection=body.remove_protection,
                        tofu=tofu,
                        gcp=session.target,
                    ),
                ),
                stream,
            )
        except Declined:
            raise
        except EasyMigrateError as exc:
            raise _in_plain_words(exc, "Then press Delete again.") from exc
        if body.delete_state_bucket and confirmed["yes"]:
            # Only after resources were really confirmed and destroyed: an empty state
            # with a non-empty approved list must never delete the bucket unasked.
            gcp_project = rec.gcp_project or ""
            stream("Deleting the state bucket")
            session.target.delete_bucket(gcp_project, pipeline.state_bucket_name(gcp_project))
        project.secrets_path.unlink(missing_ok=True)
        (project.dir / PREVIEW_FILE).unlink(missing_ok=True)

    job = _start_job(request, ctx, rec, project, store, "destroy", work)
    audit.record(
        ctx,
        request,
        "destroy.start",
        user=user,
        rec=rec,
        resources=len(approved),
        lift_protection=body.remove_protection,
        delete_bucket=body.delete_state_bucket,
        job=job.id,
    )
    return job
