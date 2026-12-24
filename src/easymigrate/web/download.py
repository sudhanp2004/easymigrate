"""The download zip: generated Terraform (local state), the report, and a README."""

from __future__ import annotations

import io
import zipfile
from importlib import resources

from easymigrate.core.pipeline import GenerateSummary
from easymigrate.core.project import Project

_READMES = {"aws": "README_download.md", "render": "README_render_download.md"}


def _steps(summary: GenerateSummary, code: str) -> str:
    return "\n\n".join(f.message for f in summary.findings if f.code == code)


def _build_steps(summary: GenerateSummary) -> str:
    """Render only: images must exist before Cloud Run can start them."""
    steps = _steps(summary, "APP-BUILD-STEPS")
    if not steps:
        return "Nothing to build: every service runs an image that already exists."
    return (
        "Cloud Run runs finished images, so build them first. The first command creates the "
        "place they are kept.\n\n```sh\n"
        "(cd terraform && tofu init && "
        "tofu apply -target=google_artifact_registry_repository.apps)\n\n"
        f"{steps}\n```"
    )


def _upload_steps(summary: GenerateSummary) -> str:
    steps = _steps(summary, "APP-UPLOAD-STEPS")
    if not steps:
        return ""
    return f"\n### 5. Upload your static sites\n\n```sh\n{steps}\n```\n"


def _readme(summary: GenerateSummary) -> str:
    name = _READMES[summary.source_cloud]
    template = resources.files("easymigrate.web").joinpath(name).read_text("utf-8")
    if summary.password_variables:
        password_vars = "\n".join(
            f"export TF_VAR_{name}='choose-a-strong-password'"
            for name in summary.password_variables
        )
    else:
        password_vars = "# none: this migration has no databases"
    return (
        template.replace("{gcp_project}", summary.gcp_project)
        .replace("{gcp_region}", summary.gcp_region)
        .replace("{password_vars}", password_vars)
        .replace("{gcp_services}", " ".join(summary.gcp_services))
        .replace("{build_steps}", _build_steps(summary))
        .replace("{upload_steps}", _upload_steps(summary))
    )


def build_zip(project: Project, summary: GenerateSummary) -> bytes:
    """`backend.tf` is left out on purpose: without it Terraform keeps its state in a local
    file, so `tofu init && tofu apply` works with nothing set up first."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        terraform_dir = project.terraform_dir
        for path in sorted(terraform_dir.glob("*.tf")):
            if path.name != "backend.tf":
                archive.write(path, f"terraform/{path.name}")
        tfvars = terraform_dir / "terraform.tfvars"
        if tfvars.exists():
            archive.write(tfvars, "terraform/terraform.tfvars")
        for path, name in (
            (project.report_md_path, "report.md"),
            (project.report_json_path, "report.json"),
        ):
            if path.exists():
                archive.write(path, name)
        archive.writestr("README.md", _readme(summary))
    return buffer.getvalue()
