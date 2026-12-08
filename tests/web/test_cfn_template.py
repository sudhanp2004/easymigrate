"""The CloudFormation role template visitors deploy, and the Render blueprint."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = json.loads((ROOT / "deploy/aws/easymigrate-readonly-role.json").read_text())
ROLE = TEMPLATE["Resources"]["EasyMigrateReadOnlyRole"]["Properties"]


def test_template_actions_equal_scan_policy():
    policy = json.loads((ROOT / "docs/aws-scan-policy.json").read_text())
    expected = {a for st in policy["Statement"] for a in st["Action"]}
    statements = ROLE["Policies"][0]["PolicyDocument"]["Statement"]
    actual = {a for st in statements for a in st["Action"]}
    assert actual == expected
    assert all(st["Effect"] == "Allow" and st["Resource"] == "*" for st in statements)


def test_template_trust_requires_external_id():
    (statement,) = ROLE["AssumeRolePolicyDocument"]["Statement"]
    assert statement["Principal"] == {"AWS": "arn:aws:iam::538342414628:user/easymigrate-web"}
    assert statement["Action"] == "sts:AssumeRole"
    assert statement["Condition"] == {"StringEquals": {"sts:ExternalId": {"Ref": "ExternalId"}}}


def test_role_name_uses_suffix_and_session_limit():
    assert ROLE["RoleName"] == {"Fn::Sub": "EasyMigrateReadOnly-${RoleSuffix}"}
    assert ROLE["MaxSessionDuration"] == 3600
    params = TEMPLATE["Parameters"]
    assert params["RoleSuffix"]["AllowedPattern"] == "^[a-f0-9]{8}$"
    assert params["ExternalId"]["MinLength"] == 16
    assert TEMPLATE["Outputs"]["RoleArn"]["Value"] == {
        "Fn::GetAtt": ["EasyMigrateReadOnlyRole", "Arn"]
    }


def test_render_yaml_starts_web_factory():
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text())
    (service,) = blueprint["services"]
    assert "easymigrate.web.app:create_web_app --factory" in service["startCommand"]
    # Rate limits read CF-Connecting-IP; uvicorn must not rewrite the client address from the
    # spoofable X-Forwarded-For.
    assert "--proxy-headers" not in service["startCommand"]
    # uvicorn's access log prints the whole URL, including an OAuth ?code= and &state=;
    # the app logs its own request line, which has the path only.
    assert "--no-access-log" in service["startCommand"]
    assert service["healthCheckPath"] == "/api/health"
    # The repo's .python-version (3.13, for local dev) must not decide Render's interpreter.
    assert '--python "$(which python)"' in service["buildCommand"]
    keys = {env["key"] for env in service["envVars"]}
    assert {
        "DATABASE_URL",
        "EASYMIGRATE_DATA_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "EASYMIGRATE_CFN_TEMPLATE_URL",
        "EASYMIGRATE_GCP_OPERATOR_PROJECT",
        "EASYMIGRATE_GCP_MASTER_KEY",
        "EASYMIGRATE_SELF_URL",
        "EASYMIGRATE_GOOGLE_CLIENT_ID",
        "EASYMIGRATE_GOOGLE_CLIENT_SECRET",
        "EASYMIGRATE_GITHUB_CLIENT_ID",
        "EASYMIGRATE_GITHUB_CLIENT_SECRET",
        "EASYMIGRATE_ADMIN_USERS",
    } <= keys


def test_render_builds_and_serves_the_web_app_from_the_same_address():
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text())
    service = blueprint["services"][0]
    assert "npm run build:hosted" in service["buildCommand"]
    env = {e["key"]: e.get("value") for e in service["envVars"]}
    assert env["EASYMIGRATE_STATIC_DIR"] == "frontend/dist"
    # one address for site and API: cookies stay first-party
    assert (
        env["EASYMIGRATE_WEB_ORIGIN"]
        == env["EASYMIGRATE_API_ORIGIN"]
        == env["EASYMIGRATE_SELF_URL"]
    )
    assert not any("sudhan" in str(v) for v in env.values())
    assert (ROOT / "frontend/.env.hosted").read_text().count("VITE_API_BASE=\n") == 1


def test_the_old_vercel_address_forwards_everything_to_the_render_site():
    vercel = json.loads((ROOT / "frontend/vercel.json").read_text())
    (redirect,) = vercel["redirects"]
    assert redirect["destination"] == "https://easymigrate-api.onrender.com/:path*"
    assert redirect["permanent"] is True


def test_keepalive_workflow_pings_the_api_every_ten_minutes():
    workflow = yaml.safe_load((ROOT / ".github/workflows/keepalive.yml").read_text())
    assert workflow[True]["schedule"] == [{"cron": "*/10 * * * *"}]  # `on:` parses as True
    (job,) = workflow["jobs"].values()
    assert "https://easymigrate-api.onrender.com/api/health" in job["steps"][0]["run"]
    assert workflow["permissions"] == {}
