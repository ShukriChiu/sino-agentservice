from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from ..clients import IcanClient, IcanError, get_ican_client

router = APIRouter(prefix="/users", tags=["users"])

IcanDep = Annotated[IcanClient, Depends(get_ican_client)]


def _wrap(call):
    """Translate IcanError -> HTTP 502/404."""
    async def runner(*args, **kwargs):
        try:
            return await call(*args, **kwargs)
        except IcanError as e:
            if e.code == 401:
                raise HTTPException(401, "iCan token expired or invalid") from e
            raise HTTPException(502, str(e)) from e
    return runner


@router.get("/lookup", summary="Find userId by phone (or fuzzy keyword)")
async def lookup_user(
    ican: IcanDep,
    phone: str | None = Query(None, description="Plaintext 11-digit phone"),
    keyword: str | None = Query(None, description="Name / nickname / SN fuzzy"),
    size: int = Query(10, ge=1, le=50),
) -> dict[str, Any]:
    if not phone and not keyword:
        raise HTTPException(422, "phone or keyword required")
    if phone:
        rec = await _wrap(ican.find_user_by_phone)(phone)
        return {"matched": rec, "user_id": rec["id"] if rec else None}
    page = await _wrap(ican.search_users)(keyword, size=size)
    return page


@router.get("/{user_id}", summary="Aggregated user data (parallel fan-out)")
async def get_user_full(user_id: str, ican: IcanDep) -> dict[str, Any]:
    return await ican.get_user_full(user_id)


@router.get("/by-phone/{phone}", summary="Aggregated user data by phone")
async def get_user_full_by_phone(phone: str, ican: IcanDep) -> dict[str, Any]:
    full = await ican.get_user_full_by_phone(phone)
    if full is None:
        raise HTTPException(404, "no user matched this phone")
    return full


@router.get("/{user_id}/info")
async def info(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_user_info)(user_id)


@router.get("/{user_id}/view")
async def view(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_user_view_info)(user_id)


@router.get("/{user_id}/glucose")
async def glucose(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_glucose)(user_id)


@router.get("/{user_id}/diet")
async def diet(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_diet)(user_id)


@router.get("/{user_id}/sport")
async def sport(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_sport)(user_id)


@router.get("/{user_id}/health-other")
async def health_other(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_health_other)(user_id)


@router.get("/{user_id}/drug")
async def drug(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_drug)(user_id)


@router.get("/{user_id}/food-scheme")
async def food_scheme(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_food_scheme)(user_id)


@router.get("/{user_id}/tags")
async def tags(
    user_id: str,
    ican: IcanDep,
    marked_only: bool = Query(False),
) -> Any:
    if marked_only:
        return await _wrap(ican.get_marked_tags)(user_id)
    return await _wrap(ican.get_tags)(user_id)


@router.get("/{user_id}/orders")
async def orders(
    user_id: str,
    ican: IcanDep,
    open_only: bool = Query(False),
    current: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
) -> Any:
    if open_only:
        return await _wrap(ican.get_open_orders)(user_id)
    return await _wrap(ican.get_order_history)(user_id, current, size)


@router.get("/{user_id}/followup")
async def followup(
    user_id: str,
    ican: IcanDep,
    current: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
) -> Any:
    return await _wrap(ican.get_followup_log)(user_id, current, size)


@router.get("/{user_id}/qw-customer")
async def qw_customer(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_qw_customer)(user_id)


# ---- sensitive --------------------------------------------------------

@router.get(
    "/{user_id}/phone",
    summary="Unmask phone (audited)",
    description=(
        "Calls iCan's audited phone-unmask endpoint. Always pass `source` so the "
        "audit log records WHY this Agent needed plaintext. Treat the result as "
        "PII: cache, do not log."
    ),
)
async def unmask_phone(
    user_id: str,
    ican: IcanDep,
    source: str = Query(..., min_length=3, description="Audit reason, e.g. 'Agent/outbound-call/session-xyz'"),
) -> dict[str, str]:
    phone = await _wrap(ican.get_user_phone)(user_id, source)
    return {"user_id": user_id, "phone": phone}
