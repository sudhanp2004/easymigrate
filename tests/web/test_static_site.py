"""The web app is served from the API's own address."""

from __future__ import annotations

import pytest

from tests.web.conftest import make_settings
from tests.web.helpers import make_client


@pytest.fixture
def site(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>EasyMigrate</title>")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("not for the web")
    client, _ = make_client(make_settings(tmp_path, static_dir=dist))
    return client


def test_the_front_page_and_any_app_route_get_the_app(site):
    for path in ("/", "/guide", "/app/scan", "/admin"):
        response = site.get(path)
        assert response.status_code == 200 and "<title>EasyMigrate</title>" in response.text


def test_the_page_carries_a_content_security_policy_and_is_not_cached(site):
    headers = site.get("/").headers
    assert "script-src 'self'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-cache"


def test_built_assets_are_served_and_cached_for_a_year(site):
    response = site.get("/assets/app-abc123.js")
    assert response.status_code == 200 and "immutable" in response.headers["cache-control"]


def test_an_unknown_api_path_is_a_404_not_the_app(site):
    response = site.get("/api/nope")
    assert response.status_code == 404 and "<title>" not in response.text


def test_the_api_still_answers_first(site):
    response = site.get("/api/health")
    assert response.status_code == 200 and "<title>" not in response.text


def test_paths_cannot_climb_out_of_the_folder(site):
    response = site.get("/..%2Fsecret.txt")
    assert "not for the web" not in response.text
    assert "not for the web" not in site.get("/%2e%2e/secret.txt").text


def test_a_static_folder_without_an_index_is_refused_at_startup(tmp_path):
    from easymigrate.web.settings import SettingsError

    with pytest.raises(SettingsError, match="index.html"):
        make_settings(tmp_path, static_dir=tmp_path / "missing", dev=False).validate({})
