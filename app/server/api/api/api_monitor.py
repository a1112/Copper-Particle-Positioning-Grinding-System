from __future__ import annotations

import ipaddress
import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app import config
from app.server.business.grinding_monitor import (
    GrindingResult,
    GrindingStatus,
    read_grinding_result,
    read_grinding_status,
)
from app.server.data import get_backend


class MonitorError(BaseModel):
    code: str
    message: str


class MonitorErrorResponse(BaseModel):
    detail: MonitorError


_bearer = HTTPBearer(
    scheme_name="GrindingMonitorToken",
    description="Instance-local grinding monitor read token.",
    auto_error=False,
)


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _error(status: int, code: str, message: str) -> HTTPException:
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return HTTPException(status, detail={"code": code, "message": message}, headers=headers)


async def require_monitor_access(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
) -> None:
    if request.client is None or not _loopback(request.client.host):
        raise _error(403, "monitor_loopback_required", "The monitoring API is local to this instance.")
    token = config.MONITOR_READ_TOKEN
    if (
        not _loopback(config.app_host)
        or not token
        or re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) is None
    ):
        raise _error(503, "monitor_disabled", "The local monitoring API is disabled.")
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode(), token.encode()
    ):
        raise _error(401, "monitor_unauthorized", "A valid monitoring bearer token is required.")
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/interop/v1/grinding",
    tags=["grinding-monitor-v1"],
    dependencies=[Depends(require_monitor_access)],
    responses={
        401: {"model": MonitorErrorResponse, "description": "Missing or invalid bearer token"},
        403: {"model": MonitorErrorResponse, "description": "Caller is outside the loopback boundary"},
        503: {"model": MonitorErrorResponse, "description": "Monitor or requested source unavailable"},
    },
)


@router.get("/status", operation_id="readGrindingStatusV1")
async def grinding_status() -> GrindingStatus:
    """Read machine status and receiver-measured HTTP telemetry freshness."""
    status = await read_grinding_status(get_backend())
    if status is None:
        raise _error(503, "monitor_source_unavailable", "An HTTP bridge status source is required.")
    return status


@router.get(
    "/results/{record_id}",
    operation_id="readGrindingResultV1",
    responses={404: {"model": MonitorErrorResponse, "description": "Record has no readable result archive"}},
)
def grinding_result(record_id: Annotated[int, Path(ge=1, le=2**63 - 1)]) -> GrindingResult:
    """Read the inspection measurements from an explicit record archive."""
    result = read_grinding_result(record_id)
    if result is None:
        raise _error(404, "grinding_result_unavailable", "This record has no readable result archive.")
    return result
