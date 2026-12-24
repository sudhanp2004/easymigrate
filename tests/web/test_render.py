"""Scanning Render on the hosted site: the key is used once and kept nowhere."""

from __future__ import annotations

import io
import logging
import zipfile

import pytest

from tests.plugins.apps.fake_render import KEY, SECRET, FakeSession
from tests.plugins.apps.test_render_pipeline import Source
from tests.web.helpers import H, make_client, start
from tests.web.test_routes import _wait_job


@pytest.fixture
def world(settings):
    client, app = make_client(settings)
    app.state.ctx.render = Source(FakeSession())
    start(client)
    return client, app


def _scan(client, key=KEY, **body):
    return client.post("/api/render/scan", headers=H, json={"api_key": key, **body})


def _scanned(client):
    job = _scan(client)
    assert job.status_code == 202, job.text
    assert _wait_job(client, job.json()["id"])["status"] == "succeeded"


def test_a_render_workspace_goes_from_key_to_download(world):
    client, _ = world
    _scanned(client)
    state = client.get("/api/project").json()
    assert state["source"]["cloud"] == "render"
    assert state["suggested_gcp_region"] == "us-west1"

    assert client.post("/api/analyze", headers=H).status_code == 200
    assert client.post("/api/resolve", headers=H, json={"accept_defaults": True}).status_code in (
        200,
        404,
        422,
    )
    from easymigrate.core import pipeline

    rec = next(iter(client.app.state.manager.store._records.values()))
    pipeline.resolve(client.app.state.manager.project_for(rec), accept_defaults=True)
    response = client.post("/api/download", headers=H, json={"gcp_project": "my-proj-1"})
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    readme = archive.read("README.md").decode()
    assert "gcloud builds submit --project my-proj-1 --pack image=" in readme
    assert "{" not in readme.replace("web_env = {", "").split("```hcl")[0]
    assert "google_cloud_run_v2_service" in archive.read("terraform/apps.tf").decode()


def test_the_key_and_secret_values_are_kept_nowhere(world, caplog):
    client, app = world
    with caplog.at_level(logging.DEBUG):
        _scanned(client)
        client.post("/api/analyze", headers=H)
    ctx = app.state.ctx
    for text in (KEY, SECRET):
        assert text not in caplog.text
        assert text not in repr(ctx.store.list_audit(50)) + repr(ctx.store.list_jobs(50))
        for path in ctx.settings.data_dir.rglob("*"):
            assert not path.is_file() or text.encode() not in path.read_bytes()


def test_a_wrong_key_is_refused_at_once_and_not_echoed(world):
    client, _ = world
    response = _scan(client, "rnd_wrong")
    assert response.status_code == 400 and "did not accept" in response.json()["detail"]
    too_long = _scan(client, "k" * 500)
    assert too_long.status_code == 422 and "kkkk" not in too_long.text


@pytest.mark.parametrize("key", ["", "two words", "a\nb", "ключ"])
def test_things_that_are_not_keys_are_refused(world, key):
    assert _scan(world[0], key).status_code == 400


def test_moving_it_for_you_is_not_offered_for_render(settings):
    from tests.web.test_transfer import FakeOperator

    client, app = make_client(settings, operator=FakeOperator())
    app.state.ctx.render = Source(FakeSession())
    start(client)
    _scanned(client)
    state = client.get("/api/transfer").json()
    assert state["enabled"] is False and state["source"] == "render"
    refused = client.post("/api/transfer/connect", headers=H, json={"gcp_project": "my-proj-1"})
    assert refused.status_code == 409 and "images built first" in refused.json()["detail"]
