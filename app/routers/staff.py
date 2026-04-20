from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from ..clients import IcanClient, IcanError, get_ican_client

router = APIRouter(prefix="/staff", tags=["staff"])

IcanDep = Annotated[IcanClient, Depends(get_ican_client)]


@router.get("/me", summary="Current logged-in iCan staff (token owner)")
async def me(ican: IcanDep) -> dict[str, Any]:
    try:
        return await ican.get_current_staff()
    except IcanError as e:
        raise HTTPException(401 if e.code == 401 else 502, str(e)) from e


@router.get("/role")
async def role(ican: IcanDep) -> dict[str, Any]:
    try:
        return await ican.get_role_info()
    except IcanError as e:
        raise HTTPException(502, str(e)) from e
