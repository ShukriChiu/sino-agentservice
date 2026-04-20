"""CGM (continuous glucose monitor) endpoints.

Three primary entry points for AI agents:

* `GET  /users/{user_id}/cgm/latest`     -> "is the sensor on + last reading"
* `GET  /users/{user_id}/cgm/dates`      -> dates with sensor data
* `POST /users/{user_id}/cgm/data`       -> raw `pointList` for chosen dates
                                            (defaults to most recent 3 days)

Plus thin wrappers for the meal-time analytics card, the active device,
and the manual finger-prick log.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ..clients import IcanClient, IcanError, get_ican_client

router = APIRouter(prefix="/users/{user_id}/cgm", tags=["cgm"])

IcanDep = Annotated[IcanClient, Depends(get_ican_client)]


def _wrap(call):
    async def runner(*args, **kwargs):
        try:
            return await call(*args, **kwargs)
        except IcanError as e:
            if e.code == 401:
                raise HTTPException(401, "iCan token expired or invalid") from e
            raise HTTPException(502, str(e)) from e

    return runner


@router.get("/latest", summary="Current sensor wear + most recent glucose reading")
async def latest(user_id: str, ican: IcanDep) -> dict[str, Any]:
    return await ican.get_cgm_latest(user_id)


@router.get("/device", summary="Active CGM device (SN, model, status, lifecycle)")
async def device(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_user_device)(user_id)


@router.get(
    "/devices",
    summary="All CGM sensors ever bound (flattened, newest first)",
    description=(
        "Lifetime device list with SN, model, status, wear duration and "
        "start/end. Raw per-sample data (`/cgm/data`) is only available for "
        "the *currently active* sensor; historical sensors expose only this "
        "aggregate row."
    ),
)
async def devices(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.list_user_cgm_devices)(user_id)


@router.get("/device-statistics", summary="Lifetime device counts")
async def device_statistics(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_device_statistics)(user_id)


@router.get("/dates", summary="All dates with CGM data (newest first)")
async def dates(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_cgm_dates)(user_id)


@router.post("/data", summary="CGM time-series + per-day analytics for chosen dates")
async def data(
    user_id: str,
    ican: IcanDep,
    dates: list[str] | None = Body(
        None,
        embed=True,
        description=(
            "List of YYYY-MM-DD dates. If omitted, defaults to the most recent "
            "`days` available for this user (see `days` query param)."
        ),
        examples=[["2026-04-20", "2026-04-19"]],
    ),
    days: int = Query(
        3, ge=1, le=14, description="Fallback when `dates` is omitted."
    ),
) -> Any:
    if not dates:
        avail = await _wrap(ican.get_cgm_dates)(user_id)
        dates = [d["date"] for d in (avail or [])[:days]]
        if not dates:
            return []
    for d in dates:
        try:
            datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(422, f"bad date {d!r}, expected YYYY-MM-DD") from None
    return await _wrap(ican.get_cgm_data)(user_id, dates)


@router.get("/meal-time", summary="Meal-window CGM analytics card")
async def meal_time(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_cgm_meal_time)(user_id)


@router.get(
    "/sensor/{device_sn}/report",
    summary="Full evaluation report for a specific sensor (active or ended)",
    description=(
        "Works for historical sensors. Returns the same payload the SCRM "
        "'综合' tab loads, including per-day `pointList`, AGP percentiles, "
        "hyper/hypo events, and indices. Use `/cgm/devices` to discover SNs."
    ),
)
async def sensor_report(user_id: str, device_sn: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_cgm_sensor_report)(user_id, device_sn)


@router.get(
    "/sensor/{device_sn}/points",
    summary="Per-day pointList for a specific sensor (slim view)",
)
async def sensor_points(user_id: str, device_sn: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_cgm_sensor_points)(user_id, device_sn)


@router.get(
    "/glucose-list",
    summary="Manual / finger-prick glucose readings (paginated)",
)
async def glucose_list(
    user_id: str,
    ican: IcanDep,
    current: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
) -> Any:
    return await _wrap(ican.get_glucose_list)(user_id, current, size)


@router.get(
    "/glucose-form",
    summary="Manual glucose entries inside a date range",
)
async def glucose_form(
    user_id: str,
    ican: IcanDep,
    begin: str = Query(..., description="YYYY-MM-DD"),
    end: str = Query(..., description="YYYY-MM-DD"),
) -> Any:
    for d in (begin, end):
        try:
            datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(422, f"bad date {d!r}, expected YYYY-MM-DD") from None
    return await _wrap(ican.get_glucose_form)(user_id, begin, end)
