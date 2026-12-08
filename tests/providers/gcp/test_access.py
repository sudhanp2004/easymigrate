"""Per-session GCP access for the hosted app: roles, token-only tofu environment, service
accounts. No network: IAM calls go through a fake session."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from easymigrate.providers.gcp import access
from easymigrate.providers.gcp.access import GcpAccessError, GcpSession, Operator


class FakeResponse:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self, status: int = 200, body: dict | None = None):
        self.response = FakeResponse(status, body)
        self.calls: list[tuple] = []

    def post(self, url, json=None):
        self.calls.append(("post", url, json))
        return self.response

    def delete(self, url):
        self.calls.append(("delete", url, None))
        return self.response


def _master_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "em-operator",
            "private_key_id": "k1",
            "private_key": pem,
            "client_email": "master@em-operator.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


WS = "0123456789abcdef0123456789abcdef"  # a workspace id: 32 hex characters


def test_session_account_email():
    assert access.service_account_email("em-operator", WS) == (
        "em-0123456789abcdef0123456789@em-operator.iam.gserviceaccount.com"
    )


def test_account_ids_are_valid_and_do_not_collide_on_a_short_prefix():
    one, other = WS, WS[:8] + "f" * 24  # same first 8 characters (the old, collidable id)
    assert access.account_id(one) != access.account_id(other)
    assert len(access.account_id(one)) == 29  # GCP allows 6-30


def test_roles_grow_with_the_services_the_migration_uses():
    base = access.roles_for(set())
    assert base == [
        "roles/compute.admin",
        "roles/iam.serviceAccountUser",
        "roles/serviceusage.serviceUsageConsumer",
        "roles/storage.admin",
    ]
    full = access.roles_for(
        {"sqladmin.googleapis.com", "servicenetworking.googleapis.com", "container.googleapis.com"}
    )
    assert set(full) - set(base) == {
        "roles/cloudsql.admin",
        "roles/servicenetworking.networksAdmin",
        "roles/container.admin",
    }
    assert "sqladmin.googleapis.com" in access.services_to_enable({"sqladmin.googleapis.com"})
    assert "compute.googleapis.com" in access.services_to_enable(set())


def test_tofu_gets_a_token_and_no_server_secret(monkeypatch, tmp_path):
    for name in (
        "DATABASE_URL",
        "EASYMIGRATE_DATA_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "EASYMIGRATE_GCP_MASTER_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        monkeypatch.setenv(name, "top-secret")
    session = GcpSession("em-x@op.iam.gserviceaccount.com", "visitor-proj", object(), "tok-123")

    values = session.tofu_env(tmp_path / "plugins")

    assert values["GOOGLE_OAUTH_ACCESS_TOKEN"] == "tok-123"
    assert values["GOOGLE_BILLING_PROJECT"] == "visitor-proj"
    assert values["GOOGLE_USER_PROJECT_OVERRIDE"] == "true"
    assert values["TF_PLUGIN_CACHE_DIR"] == str(tmp_path / "plugins")
    assert "top-secret" not in json.dumps(values)
    assert not (set(values) & {"DATABASE_URL", "AWS_SECRET_ACCESS_KEY", "EASYMIGRATE_DATA_KEY"})


def test_missing_roles_lists_what_is_not_granted():
    session = GcpSession("em-x@op", "visitor-proj", object(), "t")
    http = FakeHttp(200, {"permissions": ["compute.networks.create", "storage.buckets.create"]})

    missing = session.missing_roles({"sqladmin.googleapis.com"}, session=http)

    assert missing == [
        "roles/cloudsql.admin",
        "roles/iam.serviceAccountUser",
        "roles/serviceusage.serviceUsageConsumer",
    ]
    (call,) = http.calls
    assert call[1].endswith("/projects/visitor-proj:testIamPermissions")
    assert "cloudsql.instances.create" in call[2]["permissions"]


def test_missing_roles_all_granted_is_empty():
    session = GcpSession("em-x@op", "visitor-proj", object(), "t")
    every = [p for p, _ in access._ROLE_CHECKS.values()]
    assert session.missing_roles(set(), session=FakeHttp(200, {"permissions": every})) == []


@pytest.mark.parametrize("status", [403, 404])
def test_unreadable_project_explains_the_grant(status):
    session = GcpSession("em-x@op", "visitor-proj", object(), "t")
    with pytest.raises(GcpAccessError, match="not found, or the grant for em-x@op"):
        session.missing_roles(set(), session=FakeHttp(status))


def test_ensure_service_account_creates_and_tolerates_existing():
    http = FakeHttp(200)
    operator = Operator(_master_key(), "em-operator", session=http)
    email = operator.ensure_service_account(WS)
    assert email == "em-0123456789abcdef0123456789@em-operator.iam.gserviceaccount.com"
    _, url, body = http.calls[0]
    assert url == "https://iam.googleapis.com/v1/projects/em-operator/serviceAccounts"
    assert body["accountId"] == "em-0123456789abcdef0123456789"

    http.response = FakeResponse(409)
    assert operator.ensure_service_account(WS) == email  # already there is fine

    http.response = FakeResponse(500)
    with pytest.raises(GcpAccessError):
        operator.ensure_service_account(WS)


def test_delete_service_account_tolerates_missing():
    http = FakeHttp(404)
    Operator(_master_key(), "em-operator", session=http).delete_service_account(WS)
    assert http.calls[0][0] == "delete"
    assert http.calls[0][1].endswith(
        "/serviceAccounts/em-0123456789abcdef0123456789@em-operator.iam.gserviceaccount.com"
    )


def test_tofu_env_plugin_dir_is_a_path(tmp_path):
    values = GcpSession("e", "p", object(), "t").tofu_env(Path(tmp_path))
    assert Path(values["TF_PLUGIN_CACHE_DIR"]).is_absolute()


def test_target_credentials_fall_back_to_the_plain_ones():
    plain = object()
    assert GcpSession("e", "p", plain, "t").target_credentials is plain
    quota = object()
    assert GcpSession("e", "p", plain, "t", quota).target_credentials is quota


def test_tofu_may_install_only_the_google_provider(tmp_path):
    values = GcpSession("e", "p", object(), "t").tofu_env(tmp_path / "plugins")

    config = Path(values["TF_CLI_CONFIG_FILE"]).read_text()

    # the Terraform state lives in a bucket the visitor controls: a provider named there must
    # not be installable, or it would run on our server beside the master key
    assert 'include = ["registry.opentofu.org/hashicorp/google"]' in config
    assert config.count("include") == 1 and "exclude" not in config
    assert "filesystem_mirror" not in config and "network_mirror" not in config
