"""Connecting the visitor's AWS account through the read-only role they create."""

from __future__ import annotations

import re
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from easymigrate.core.errors import SourceConnectionError
from easymigrate.core.regions import REGION_MAP
from easymigrate.ir.base import StrictModel
from easymigrate.web import audit
from easymigrate.web.deps import Ctx, Ws

router = APIRouter()

ROLE_ARN = re.compile(r"^arn:aws:iam::\d{12}:role/[\w+=,.@/-]{1,128}$")


class ConnectRequest(StrictModel):
    region: str
    role_arn: str


def _connect_error(message: str) -> str:
    if "AssumeRole" in message:
        return (
            "AWS refused access to that role. Check the stack shows CREATE_COMPLETE and that "
            "it was created from this browser's link — a stack made in another session has a "
            "different external ID."
        )
    return message


@router.get("/api/aws/setup")
def aws_setup(region: str, rec: Ws, ctx: Ctx) -> dict:
    if region not in REGION_MAP:
        raise HTTPException(status_code=400, detail="Pick one of the listed AWS regions.")
    name = f"EasyMigrateReadOnly-{rec.ws8}"
    template = ctx.settings.cfn_template_url
    url = (
        f"https://console.aws.amazon.com/cloudformation/home?region={region}"
        f"#/stacks/quickcreate?templateURL={quote(template, safe='')}"
        f"&stackName={name}&param_ExternalId={rec.external_id}&param_RoleSuffix={rec.ws8}"
    )
    return {
        "external_id": rec.external_id,
        "stack_name": name,
        "role_name": name,
        "template_url": template,
        "regions": sorted(REGION_MAP),
        "quick_create_url": url,
    }


@router.post("/api/aws/connect")
def aws_connect(body: ConnectRequest, request: Request, rec: Ws, ctx: Ctx) -> dict:
    region = body.region.strip()
    role_arn = body.role_arn.strip()
    if region not in REGION_MAP:
        raise HTTPException(status_code=400, detail="Pick one of the listed AWS regions.")
    if not ROLE_ARN.match(role_arn):
        raise HTTPException(
            status_code=400,
            detail=(
                "That doesn't look like a role ARN. Copy the RoleArn value from the stack's "
                "Outputs tab; it starts with arn:aws:iam::"
            ),
        )
    try:
        connection = ctx.source.connect(
            region=region,
            role_arn=role_arn,
            external_id=rec.external_id,
            session_name=f"easymigrate-{rec.ws8}",
        )
    except SourceConnectionError as exc:
        raise HTTPException(status_code=400, detail=_connect_error(str(exc))) from None
    account_id = ctx.source.account_id(connection)
    rec.region, rec.role_arn, rec.account_id = region, role_arn, account_id
    ctx.store.update(rec)
    audit.record(ctx, request, "aws.connect", rec=rec, account_id=account_id, region=region)
    return {"account_id": account_id}
