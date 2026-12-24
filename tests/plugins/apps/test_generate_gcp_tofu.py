"""The generated Terraform is valid for the real Google provider, including with awkward names."""

from __future__ import annotations

import pytest

from easymigrate.engine.tofu import Tofu, ensure_tofu
from tests.plugins.apps.fake_render import DB, FakeSession, service, workspace
from tests.plugins.apps.test_render_pipeline import generated


def _validate(project):
    (project.terraform_dir / "backend.tf").unlink()
    tofu = Tofu(ensure_tofu(), project.terraform_dir)
    tofu.init(backend=False)
    tofu.validate()


@pytest.mark.tofu
def test_defaults_validate(tmp_path):
    _validate(generated(tmp_path)[0])


@pytest.mark.tofu
def test_other_choices_validate(tmp_path):
    choose = [
        ("strategy: signed_calls", "strategy: internal_only"),
        ("strategy: always_on", "strategy: scale_to_zero"),
        ("strategy: bucket_mount", "strategy: ephemeral"),
        ("strategy: skip", "strategy: create"),
        ("strategy: terraform_variables", "strategy: omit"),
    ]
    _validate(generated(tmp_path, choose=choose)[0])


@pytest.mark.tofu
def test_names_that_look_like_terraform_are_only_text(tmp_path):
    data = workspace()
    evil = '${file("/etc/hostname")}'
    data["/services"][1].append(
        service(
            "srv-evil",
            f'x"\n{evil}',
            "web_service",
            runtime="docker",
            envSpecificDetails={
                "dockerCommand": f'echo "{evil}" %{{ if true }}',
                "dockerContext": ".",
                "dockerfilePath": "Dockerfile",
            },
            healthCheckPath=f"/{evil}",
        )
    )
    data["/postgres"][1][0] |= {"databaseUser": f'u"{evil}', "databaseName": f"d {evil}"}
    data["/services/srv-evil/env-vars"] = (
        "envVar",
        [
            {"key": f'K"{evil}', "value": "1"},
            {"key": "GOOD", "value": "1"},
            {"key": "DATABASE_URL", "value": f"postgres://{DB}/x"},
        ],
    )
    project, _, tf = generated(tmp_path, session=FakeSession(data))
    code = "\n".join(line for line in tf.splitlines() if not line.lstrip().startswith("#"))
    assert "${file(" not in code.replace("$${file(", "")  # only ever escaped
    _validate(project)
