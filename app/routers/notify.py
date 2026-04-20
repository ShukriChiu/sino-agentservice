"""Notification / push endpoints (sino-notice).

Lets the agent trigger immediate or scheduled push notifications to users
through the SCRM messaging stack.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ..clients import IcanClient, IcanError, get_ican_client

router = APIRouter(prefix="/notify", tags=["notify"])

IcanDep = Annotated[IcanClient, Depends(get_ican_client)]
PayloadDep = Annotated[dict[str, Any], Body(...)]


def _wrap(call):
    async def runner(*args, **kwargs):
        try:
            return await call(*args, **kwargs)
        except IcanError as e:
            if e.code == 401:
                raise HTTPException(401, "iCan token expired or invalid") from e
            raise HTTPException(502, str(e)) from e
    return runner


@router.post(
    "/push-now",
    summary="Trigger an immediate push to one or more users",
    description=(
        "Payload: { messageTypeId, userIds[], title, content, "
        "templateData?, channel? }."
    ),
)
async def push_now(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.push_message_now)(payload)


@router.post("/push", summary="Create a scheduled / template push")
async def push_submit(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.submit_push)(payload)


@router.delete("/push/{push_id}", summary="Delete a scheduled push")
async def push_remove(push_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_push)(push_id)
