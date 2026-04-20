from typing import Any

from fastapi import APIRouter

from ..auth.token_provider import get_token_provider

router = APIRouter(prefix="/meta", tags=["meta"])


@router.get("/auth", summary="Token mode and expiry (no secrets)")
async def auth_status() -> dict[str, Any]:
    return get_token_provider().status()
