"""The report in the browser and the downloadable zip (Terraform + report + README)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from easymigrate.core import pipeline
from easymigrate.core.errors import EasyMigrateError
from easymigrate.core.report import build_report
from easymigrate.ir.base import StrictModel
from easymigrate.web import audit
from easymigrate.web.deps import Ctx, Proj, Ws
from easymigrate.web.download import build_zip
from easymigrate.web.transfer import GCP_PROJECT, GCP_REGION

router = APIRouter()

DEFAULT_GCP_PROJECT = "my-gcp-project"


class DownloadRequest(StrictModel):
    gcp_project: str = ""
    gcp_region: str | None = None


@router.get("/api/report-markdown")
def report_markdown(current: Proj) -> dict:
    if current.load_config().source is None:
        raise HTTPException(status_code=400, detail="No report yet. Run the scan first.")
    return {"markdown": build_report(current).to_markdown()}


@router.post("/api/download")
def download(body: DownloadRequest, request: Request, rec: Ws, current: Proj, ctx: Ctx) -> Response:
    gcp_project = body.gcp_project.strip() or DEFAULT_GCP_PROJECT
    if not GCP_PROJECT.match(gcp_project):
        raise HTTPException(
            status_code=400,
            detail=(
                "That isn't a valid Google Cloud project ID: 6–30 lowercase letters, digits "
                "or hyphens, starting with a letter. Leave it empty to fill it in later."
            ),
        )
    gcp_region = (body.gcp_region or "").strip() or None
    if gcp_region is not None and not GCP_REGION.match(gcp_region):
        raise HTTPException(status_code=400, detail="That isn't a Google Cloud region name.")
    try:
        summary = pipeline.generate(current, gcp_project=gcp_project, gcp_region=gcp_region)
    except EasyMigrateError as exc:
        if "no GCP region mapping" in str(exc):
            raise HTTPException(
                status_code=400,
                detail=(
                    "EasyMigrate doesn't know which Google Cloud region matches the scanned "
                    "region. Pick a Google Cloud region and download again."
                ),
            ) from None
        raise
    audit.record(ctx, request, "download", rec=rec, files=len(summary.files))
    source_config = current.load_config().source
    account = source_config.account_id if source_config else (rec.account_id or "aws")
    region = source_config.region if source_config else (rec.region or "region")
    return Response(
        content=build_zip(current, summary),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="easymigrate-{account}-{region}.zip"'
        },
    )
