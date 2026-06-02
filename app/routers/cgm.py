"""CGM (continuous glucose monitor) endpoints.

Three primary entry points for AI agents:

* `GET  /users/{user_id}/cgm/latest`     -> "is the sensor on + last reading"
* `GET  /users/{user_id}/cgm/dates`      -> dates with sensor data
* `POST /users/{user_id}/cgm/data`       -> raw `pointList` for chosen dates
                                            (defaults to most recent 3 days)
* `GET  /users/{user_id}/cgm/all-points` -> raw `pointList` across **every**
                                            historical sensor in one call
                                            (parallel fan-out)

Plus thin wrappers for the meal-time analytics card, the active device,
and the manual finger-prick log.
"""
from __future__ import annotations

import asyncio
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
    "/detail-time",
    summary="Active-sensor CGM detail time series (raw upstream)",
)
async def detail_time(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_cgm_detail_time)(user_id)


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


def _parse_date(s: str, field: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, f"bad {field}={s!r}, expected YYYY-MM-DD") from None


@router.get(
    "/all-points",
    summary="Raw pointList across ALL historical sensors (parallel fan-out)",
    description=(
        "One-call dump of every CGM raw sample this user ever produced. "
        "Discovers sensors via `/cgm/devices` then fans out "
        "`/cgm/sensor/{sn}/points` in parallel. Filter by `since` / `until` "
        "(YYYY-MM-DD, inclusive) to skip old sensors and trim per-day arrays. "
        "Failures of individual sensors land in `_errors` and do not fail the "
        "whole call. Use `include_empty=true` to keep 0-point sensors."
    ),
)
async def all_points(
    user_id: str,
    ican: IcanDep,
    since: str | None = Query(
        None, description="Drop sensors that ended before this date (YYYY-MM-DD)"
    ),
    until: str | None = Query(
        None, description="Drop sensors that started after this date (YYYY-MM-DD)"
    ),
    include_empty: bool = Query(
        False, description="Keep sensors with 0 points (e.g. failed wears)"
    ),
    concurrency: int = Query(
        4, ge=1, le=16, description="Max parallel sensor fetches"
    ),
) -> dict[str, Any]:
    since_dt = _parse_date(since, "since") if since else None
    until_dt = _parse_date(until, "until") if until else None
    if since_dt and until_dt and since_dt > until_dt:
        raise HTTPException(422, "since must be <= until")

    devices = await _wrap(ican.list_user_cgm_devices)(user_id) or []

    def _in_window(dev: dict[str, Any]) -> bool:
        end = (dev.get("detection_end") or "")[:10]
        start = (dev.get("detection_start") or "")[:10]
        if since_dt and end and end < since_dt.strftime("%Y-%m-%d"):
            return False
        if until_dt and start and start > until_dt.strftime("%Y-%m-%d"):
            return False
        return True

    selected = [d for d in devices if d.get("device_sn") and _in_window(d)]

    sem = asyncio.Semaphore(concurrency)

    async def _fetch(dev: dict[str, Any]) -> tuple[str, dict[str, Any] | Exception]:
        sn = dev["device_sn"]
        async with sem:
            try:
                return sn, await ican.get_cgm_sensor_points(user_id, sn)
            except IcanError as e:
                return sn, e
            except Exception as e:  # noqa: BLE001
                return sn, e

    results = await asyncio.gather(*(_fetch(d) for d in selected))

    errors: dict[str, str] = {}
    by_sn: dict[str, dict[str, Any]] = {}
    for sn, res in results:
        if isinstance(res, Exception):
            errors[sn] = str(res)
        else:
            by_sn[sn] = res

    since_str = since_dt.strftime("%Y-%m-%d") if since_dt else None
    until_str = until_dt.strftime("%Y-%m-%d") if until_dt else None

    sensors: list[dict[str, Any]] = []
    grand_total = 0
    for dev in selected:
        sn = dev["device_sn"]
        rep = by_sn.get(sn)
        if rep is None:
            continue
        days = []
        for d in rep.get("days") or []:
            date = d.get("date")
            if since_str and date and date < since_str:
                continue
            if until_str and date and date > until_str:
                continue
            days.append(d)
        total_points = sum(len(d.get("points") or []) for d in days)
        if not include_empty and total_points == 0:
            continue
        sensors.append(
            {
                "device_sn": sn,
                "model": dev.get("model"),
                "status": dev.get("status"),
                "status_name": dev.get("status_name"),
                "is_active": dev.get("is_active"),
                "start_date": rep.get("start_date"),
                "end_date": rep.get("end_date"),
                "total_points": total_points,
                "days": days,
            }
        )
        grand_total += total_points

    sensors.sort(key=lambda s: s.get("start_date") or "", reverse=True)

    return {
        "user_id": user_id,
        "since": since_str,
        "until": until_str,
        "sensor_count_total": len(devices),
        "sensor_count_in_window": len(selected),
        "sensor_count_returned": len(sensors),
        "total_points": grand_total,
        "_errors": errors,
        "sensors": sensors,
    }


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
