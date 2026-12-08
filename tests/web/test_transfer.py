"""Hosted transfer: connect Google Cloud, plan, apply, inspect, destroy. The pipeline, the
OpenTofu binary and Google Cloud are faked at their seams; the wiring is what is under test."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from easymigrate.core import pipeline, registry
from easymigrate.core.errors import Declined
from easymigrate.core.pipeline import DestroySummary
from easymigrate.core.project import TargetConfig
from easymigrate.engine.tofu import TofuError
from tests.web.helpers import H, make_client, start
from tests.web.test_download import _ready
from tests.web.test_routes import _wait_job

TOKEN_ENV = {"GOOGLE_OAUTH_ACCESS_TOKEN": "tok-1", "GOOGLE_BILLING_PROJECT": "my-proj-1"}
LOCK_ERROR = (
    "Error: Error acquiring the state lock\n\nLock Info:\n  ID:        1700000000000000\n"
    "  Path:      gs://b/easymigrate/default.tflock\n"
)


class FakeTarget:
    pass


class FakeSession:
    def __init__(self, email: str, missing: list[str]):
        self.email = email
        self.target = FakeTarget()
        self.missing = missing
        self.asked_services: set[str] | None = None

    def tofu_env(self, plugin_dir: Path) -> dict[str, str]:
        return dict(TOKEN_ENV, TF_PLUGIN_CACHE_DIR=str(plugin_dir))

    def missing_roles(self, services: set[str]) -> list[str]:
        self.asked_services = services
        return self.missing


class FakeOperator:
    def __init__(self):
        self.created: list[str] = []
        self.deleted: list[str] = []
        self.missing: list[str] = []
        self.sessions: list[FakeSession] = []

    def ensure_service_account(self, workspace_id: str) -> str:
        self.created.append(workspace_id)
        return f"em-{workspace_id[:26]}@operator.iam.gserviceaccount.com"

    def delete_service_account(self, workspace_id: str) -> None:
        self.deleted.append(workspace_id)

    def session(self, workspace_id: str, gcp_project: str) -> FakeSession:
        session = FakeSession(
            f"em-{workspace_id[:26]}@operator.iam.gserviceaccount.com", self.missing
        )
        self.sessions.append(session)
        return session


class FakeTofu:
    def __init__(self):
        self.inits: list[dict] = []
        self.unlocked: list[str] = []

    def init(self, backend_config=None, *, backend=True):
        self.inits.append(backend_config or {})

    def force_unlock(self, lock_id: str) -> None:
        self.unlocked.append(lock_id)


@pytest.fixture
def tofu(monkeypatch):
    fake = FakeTofu()
    fake.envs = []
    monkeypatch.setattr(registry, "ensure_tofu", lambda cache_dir=None: Path("/fake/tofu"))

    def new_tofu(binary, workdir, extra_env=None):
        fake.envs.append(extra_env)
        fake.workdir = workdir
        return fake

    monkeypatch.setattr(registry, "new_tofu", new_tofu)
    return fake


@pytest.fixture
def world(settings):
    operator = FakeOperator()
    client, app = make_client(settings, operator=operator)
    rec, project = _ready(client, app)
    return client, app, operator, rec, project


def _connect(client, gcp_project="my-proj-1"):
    return client.post("/api/transfer/connect", headers=H, json={"gcp_project": gcp_project})


def test_transfer_is_off_without_an_operator(settings):
    client, _ = make_client(settings)
    start(client)
    assert client.get("/api/transfer").json()["enabled"] is False
    response = _connect(client)
    assert response.status_code == 503
    assert "not switched on" in response.json()["detail"]


def test_connect_creates_the_account_and_shows_the_grant(world):
    client, _, operator, rec, _ = world

    response = _connect(client)

    assert response.status_code == 200, response.text
    gcp = response.json()["gcp"]
    email = f"em-{rec.id[:26]}@operator.iam.gserviceaccount.com"
    assert operator.created == [rec.id]
    assert gcp["project"] == "my-proj-1" and gcp["sa_email"] == email
    lines = gcp["grant_command"].splitlines()
    assert f"--member=serviceAccount:{email}" in lines[0]
    assert "gcloud projects add-iam-policy-binding my-proj-1" in lines[0]
    assert any("--role=roles/compute.admin" in line for line in lines)
    assert all(line.endswith("--condition=None") for line in lines)
    assert gcp["enable_command"].startswith("gcloud services enable compute.googleapis.com")
    assert gcp["enable_command"].endswith("--project my-proj-1")


def test_connect_rejects_a_project_name_that_is_not_an_id(world):
    client, _, operator, *_ = world
    response = _connect(client, "My Project")
    assert response.status_code == 400
    assert "project ID" in response.json()["detail"]
    assert operator.created == []


def test_access_test_lists_the_missing_roles(world):
    client, _, operator, *_ = world
    _connect(client)
    operator.missing = ["roles/compute.admin"]

    result = client.post("/api/transfer/test", headers=H).json()

    assert result == {"ok": False, "missing_roles": ["roles/compute.admin"]}
    operator.missing = []
    assert client.post("/api/transfer/test", headers=H).json()["ok"] is True


def test_transfer_actions_need_a_connection(world):
    client, *_ = world
    for path, body in [
        ("/api/transfer/plan", {}),
        ("/api/transfer/apply", {"plan_fingerprint": "x"}),
        ("/api/transfer/inspect", None),
        ("/api/transfer/test", None),
    ]:
        response = client.post(path, headers=H, json=body)
        assert response.status_code == 400, (path, response.text)
        assert response.json()["detail"] == "Connect Google Cloud first."


def test_plan_runs_with_the_session_target_and_a_token_only_environment(world, tofu, monkeypatch):
    client, _, operator, rec, project = world
    _connect(client)
    seen: dict = {}

    def fake_plan(proj, **kwargs):
        seen.update(kwargs)
        proj.write_json(proj.dir / "planned.json", {})
        proj.save_config(
            proj.load_config().model_copy(
                update={
                    "target": TargetConfig(cloud="gcp", project="my-proj-1", region="asia-south1")
                }
            )
        )

    monkeypatch.setattr(pipeline, "plan", fake_plan)

    job = client.post(
        "/api/transfer/plan",
        headers=H,
        json={"gcp_region": "europe-west1", "db_passwords": {"database_instance:db": "S3cret!pw"}},
    )

    assert job.status_code == 202, job.text
    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"
    assert seen["gcp_project"] == "my-proj-1" and seen["gcp_region"] == "europe-west1"
    assert seen["gcp"] is operator.sessions[0].target
    assert seen["tofu"] is tofu
    assert seen["confirm_bucket"]("any") is True
    assert seen["ask_password"] is None
    assert seen["db_passwords"] == {"database_instance:db": "S3cret!pw"}
    # OpenTofu gets exactly the session's environment: a token, and no server secrets.
    assert set(tofu.envs[0]) == {
        "GOOGLE_OAUTH_ACCESS_TOKEN",
        "GOOGLE_BILLING_PROJECT",
        "TF_PLUGIN_CACHE_DIR",
    }
    assert client.get("/api/transfer").json()["gcp_region"] == "asia-south1"


def test_plan_rejects_a_bad_region(world):
    client, *_ = world
    _connect(client)
    response = client.post("/api/transfer/plan", headers=H, json={"gcp_region": "Mars Base"})
    assert response.status_code == 400


def test_one_heavy_job_at_a_time_across_the_server(world, tofu):
    client, app, *_ = world
    _connect(client)
    app.state.heavy.acquire("someone-else")

    response = client.post("/api/transfer/plan", headers=H, json={})

    assert response.status_code == 503
    assert "busy" in response.json()["detail"]


def test_the_heavy_slot_is_freed_when_the_job_ends(world, tofu, monkeypatch):
    client, app, *_ = world
    _connect(client)
    monkeypatch.setattr(pipeline, "plan", lambda proj, **kw: None)
    job = client.post("/api/transfer/plan", headers=H, json={}).json()
    _wait_job(client, job["id"])
    for _ in range(200):
        if app.state.heavy.active() == 0:
            break
        time.sleep(0.01)
    assert app.state.heavy.active() == 0


def _planned(project):
    project.save_config(
        project.load_config().model_copy(
            update={"target": TargetConfig(cloud="gcp", project="my-proj-1", region="asia-south1")}
        )
    )
    project.write_json(project.plan_lock_path, {"hashes": {}})
    project.tfplan_path.write_bytes(b"plan")
    project.write_json(
        project.plan_summary_path,
        {
            "add": 3,
            "change": 0,
            "destroy": 0,
            "changed_or_destroyed": [],
            "plan_text_path": str(project.plan_txt_path),
            "findings": [],
        },
    )
    project.write_text(project.plan_txt_path, "Plan: 3 to add")


def test_apply_needs_the_reviewed_plan(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    _planned(project)
    monkeypatch.setattr(pipeline, "apply", lambda proj, **kw: None)

    stale = client.post("/api/transfer/apply", headers=H, json={"plan_fingerprint": "old"})

    assert stale.status_code == 409
    assert "Plan again" in stale.json()["detail"]


def test_apply_inits_first_then_applies_the_saved_plan_and_drops_the_passwords(
    world, tofu, monkeypatch
):
    client, app, _, _, project = world
    _connect(client)
    _planned(project)
    project.write_secrets({"db_pw": "S3cret!pw"})
    fingerprint = client.get("/api/transfer").json()["plan"]["fingerprint"]
    order: list[str] = []
    tofu.init = lambda backend_config=None, backend=True: order.append(f"init {backend_config}")

    def fake_apply(proj, *, confirm, stream, tofu):
        order.append("apply")
        assert confirm(None) is True

    monkeypatch.setattr(pipeline, "apply", fake_apply)
    # the plan lock hashes the secrets file; the fingerprint is of the lock file itself
    job = client.post("/api/transfer/apply", headers=H, json={"plan_fingerprint": fingerprint})

    assert job.status_code == 202, job.text
    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"
    assert order == [
        "init {'bucket': 'my-proj-1-easymigrate-tfstate', 'prefix': 'easymigrate'}",
        "apply",
    ]
    assert not project.secrets_path.exists()
    assert client.get("/api/transfer").json()["applied"] is True


def _fake_destroy(summary: DestroySummary, calls: list):
    def destroy(proj, *, confirm, stream, **kwargs):
        calls.append(kwargs)
        if not confirm(summary):
            raise Declined("destroy declined")

    return destroy


def test_inspect_lists_what_would_be_destroyed_without_destroying(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    calls: list = []
    summary = DestroySummary("my-proj-1", ["a.b", "c.d"], ["a.b"])
    monkeypatch.setattr(pipeline, "destroy", _fake_destroy(summary, calls))

    job = client.post("/api/transfer/inspect", headers=H)

    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"
    preview = client.get("/api/transfer").json()["preview"]
    assert preview["addresses"] == ["a.b", "c.d"] and preview["protected"] == ["a.b"]
    assert calls[0]["remove_protection"] is True  # only so it reaches the question; it says no


def test_destroy_only_proceeds_on_what_the_visitor_saw(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    calls: list = []
    summary = DestroySummary("my-proj-1", ["a.b", "c.d"], [])
    monkeypatch.setattr(pipeline, "destroy", _fake_destroy(summary, calls))
    monkeypatch.setattr(pipeline, "ensure_password_placeholders", lambda proj: False)

    changed = client.post(
        "/api/transfer/destroy", headers=H, json={"addresses": ["a.b"], "remove_protection": False}
    )
    record = _wait_job(client, changed.json()["id"])
    assert record["status"] == "failed"
    assert "changed since you looked" in record["error"]

    for _ in range(100):
        if (
            client.get("/api/transfer").status_code == 200
            and not client.get("/api/project").json()["active_job"]
        ):
            break
        time.sleep(0.01)
    ok = client.post(
        "/api/transfer/destroy",
        headers=H,
        json={"addresses": ["c.d", "a.b"], "remove_protection": True, "delete_state_bucket": True},
    )
    assert _wait_job(client, ok.json()["id"])["status"] == "succeeded"
    assert calls[-1]["remove_protection"] is True and calls[-1]["delete_state_bucket"] is True


def test_destroy_needs_a_selection(world):
    client, *_ = world
    _connect(client)
    response = client.post("/api/transfer/destroy", headers=H, json={"addresses": []})
    assert response.status_code == 400


def test_a_lock_left_by_a_killed_job_is_released_once(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    (project.dir / "killed_job").write_text("1")
    attempts = {"n": 0}

    def flaky_plan(proj, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise TofuError(LOCK_ERROR)

    monkeypatch.setattr(pipeline, "plan", flaky_plan)

    job = client.post("/api/transfer/plan", headers=H, json={})

    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"
    assert tofu.unlocked == ["1700000000000000"]
    assert attempts["n"] == 2
    assert not (project.dir / "killed_job").exists()


def test_a_lock_is_left_alone_when_no_job_was_killed(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)

    def locked(proj, **kwargs):
        raise TofuError(LOCK_ERROR)

    monkeypatch.setattr(pipeline, "plan", locked)

    job = client.post("/api/transfer/plan", headers=H, json={})

    record = _wait_job(client, job.json()["id"])
    assert record["status"] == "failed" and "state lock" in record["error"]
    assert tofu.unlocked == []


def test_disconnect_deletes_the_account_but_not_while_resources_exist(world, tofu, monkeypatch):
    client, _, operator, rec, project = world
    _connect(client)
    _planned(project)
    monkeypatch.setattr(pipeline, "apply", lambda proj, **kw: None)
    fingerprint = client.get("/api/transfer").json()["plan"]["fingerprint"]
    job = client.post("/api/transfer/apply", headers=H, json={"plan_fingerprint": fingerprint})
    _wait_job(client, job.json()["id"])

    refused = client.post("/api/transfer/disconnect", headers=H)
    assert (
        refused.status_code == 409 and "Destroy what was created first" in refused.json()["detail"]
    )
    assert operator.deleted == []


def test_disconnect_when_nothing_was_built(world):
    client, _, operator, rec, _ = world
    _connect(client)
    state = client.post("/api/transfer/disconnect", headers=H).json()
    assert state["gcp"] is None
    assert operator.deleted == [rec.id]


def test_deleting_the_workspace_deletes_the_google_account(world):
    client, _, operator, rec, _ = world
    _connect(client)
    assert client.delete("/api/workspace", headers=H).status_code == 204
    assert operator.deleted == [rec.id]


def test_the_app_pings_its_own_health_url_to_stay_awake(settings, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from easymigrate.web import app as app_module
    from easymigrate.web.app import create_web_app
    from easymigrate.web.store import MemoryStore

    pings: list[str] = []
    monkeypatch.setattr(app_module, "KEEPALIVE_EVERY_S", 0.01)
    monkeypatch.setattr(app_module, "_ping", pings.append)
    app = create_web_app(
        replace(settings, self_url="https://api.example/"), store=MemoryStore(), source=object()
    )

    with TestClient(app):
        for _ in range(200):
            if pings:
                break
            time.sleep(0.01)

    assert pings and pings[0] == "https://api.example/api/health"


def test_no_self_ping_when_no_url_is_set(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from easymigrate.web import app as app_module
    from easymigrate.web.app import create_web_app
    from easymigrate.web.store import MemoryStore

    pings: list[str] = []
    monkeypatch.setattr(app_module, "KEEPALIVE_EVERY_S", 0.01)
    monkeypatch.setattr(app_module, "_ping", pings.append)
    with TestClient(create_web_app(settings, store=MemoryStore(), source=object())):
        time.sleep(0.1)
    assert pings == []


def test_settings_read_the_transfer_variables():
    from easymigrate.web.settings import WebSettings

    s = WebSettings.from_env(
        {
            "EASYMIGRATE_WEB_DEV": "1",
            "EASYMIGRATE_GCP_OPERATOR_PROJECT": "em-operator",
            "EASYMIGRATE_GCP_MASTER_KEY": "{}",
            "EASYMIGRATE_SELF_URL": "https://api.example",
        }
    )
    assert (s.gcp_operator_project, s.gcp_master_key, s.self_url) == (
        "em-operator",
        "{}",
        "https://api.example",
    )


def _failing(message: str):
    def fail(proj, **kwargs):
        raise TofuError(message)

    return fail


@pytest.mark.parametrize(
    "message",
    [
        "Error: googleapi: Error 409: The resource 'x/instances/vm' already exists, alreadyExists",
        "Error: subnet is already being used by 'x/instances/vm', resourceInUseByAnotherResource",
    ],
)
def test_a_resource_outside_the_record_gets_a_plain_explanation(world, tofu, monkeypatch, message):
    client, _, _, _, project = world
    _connect(client)
    _planned(project)
    fingerprint = client.get("/api/transfer").json()["plan"]["fingerprint"]
    monkeypatch.setattr(
        pipeline,
        "apply",
        _failing(message + "\nstate is safe in the bucket; re-run `easymigrate plan` then `apply`"),
    )

    job = client.post("/api/transfer/apply", headers=H, json={"plan_fingerprint": fingerprint})

    error = _wait_job(client, job.json()["id"])["error"]
    assert "lost connection" in error and "Delete that one resource" in error
    assert "easymigrate" not in error.replace("EasyMigrate", "")  # no command-line advice


def test_other_failures_keep_their_text_without_command_line_advice(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    _planned(project)
    fingerprint = client.get("/api/transfer").json()["plan"]["fingerprint"]
    monkeypatch.setattr(
        pipeline,
        "apply",
        _failing(
            "Error: quota exceeded\n"
            "state is safe in the bucket; re-run `easymigrate plan` then `apply`"
        ),
    )

    job = client.post("/api/transfer/apply", headers=H, json={"plan_fingerprint": fingerprint})

    error = _wait_job(client, job.json()["id"])["error"]
    assert error.startswith("Error: quota exceeded")
    assert "lost connection" not in error
    assert "`easymigrate" not in error
    assert error.endswith("Make the plan again, then create again.")


def test_a_failed_destroy_says_how_to_continue(world, tofu, monkeypatch):
    client, _, _, _, project = world
    _connect(client)
    monkeypatch.setattr(pipeline, "ensure_password_placeholders", lambda proj: False)
    monkeypatch.setattr(
        pipeline,
        "destroy",
        _failing(
            "Error: resourceInUseByAnotherResource\n"
            "fix the error above and re-run `easymigrate destroy`"
        ),
    )

    job = client.post("/api/transfer/destroy", headers=H, json={"addresses": ["a.b"]})

    error = _wait_job(client, job.json()["id"])["error"]
    assert "Delete that one resource" in error
    assert "`easymigrate" not in error
    assert error.endswith("Then press Delete again.")


def test_destroy_tries_again_when_the_connection_drops(world, tofu, monkeypatch):
    from easymigrate.web import transfer

    monkeypatch.setattr(transfer, "_RETRY_PAUSE_S", 0)
    client, _, _, _, project = world
    _connect(client)
    monkeypatch.setattr(pipeline, "ensure_password_placeholders", lambda proj: False)
    calls = {"n": 0}

    def flaky(proj, *, confirm, stream, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TofuError(
                'Error: Get "https://compute.googleapis.com/x": http2: client connection lost'
            )

    monkeypatch.setattr(pipeline, "destroy", flaky)

    job = client.post("/api/transfer/destroy", headers=H, json={"addresses": ["a.b"]})

    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"
    assert calls["n"] == 3


def test_destroy_gives_up_after_three_lost_connections(world, tofu, monkeypatch):
    from easymigrate.web import transfer

    monkeypatch.setattr(transfer, "_RETRY_PAUSE_S", 0)
    client, _, _, _, project = world
    _connect(client)
    monkeypatch.setattr(pipeline, "ensure_password_placeholders", lambda proj: False)
    calls = {"n": 0}

    def always(proj, **kwargs):
        calls["n"] += 1
        raise TofuError("Error: http2: client connection lost")

    monkeypatch.setattr(pipeline, "destroy", always)

    job = client.post("/api/transfer/destroy", headers=H, json={"addresses": ["a.b"]})

    record = _wait_job(client, job.json()["id"])
    assert record["status"] == "failed" and calls["n"] == 3
    assert record["error"].endswith("Then press Delete again.")


def test_destroy_does_not_retry_other_errors(world, tofu, monkeypatch):
    from easymigrate.web import transfer

    monkeypatch.setattr(transfer, "_RETRY_PAUSE_S", 0)
    client, _, _, _, project = world
    _connect(client)
    monkeypatch.setattr(pipeline, "ensure_password_placeholders", lambda proj: False)
    calls = {"n": 0}

    def denied(proj, **kwargs):
        calls["n"] += 1
        raise TofuError("Error: 403 permission denied")

    monkeypatch.setattr(pipeline, "destroy", denied)

    job = client.post("/api/transfer/destroy", headers=H, json={"addresses": ["a.b"]})

    assert _wait_job(client, job.json()["id"])["status"] == "failed"
    assert calls["n"] == 1
