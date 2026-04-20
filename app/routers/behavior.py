"""Behavior + wearable endpoints (HR, sleep, steps, SpO2, stress, body temp,
diet, sport, drug intake).

All paginated. Same auth/token plumbing as CGM routes.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ..clients import IcanClient, IcanError, get_ican_client

router = APIRouter(prefix="/users/{user_id}", tags=["behavior"])
write_router = APIRouter(prefix="/writes", tags=["behavior-write"])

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


PAGE = Query(1, ge=1, description="page number, 1-indexed")
SIZE = Query(50, ge=1, le=200, description="page size")


# ── Wearable streams ──────────────────────────────────────────────

@router.get("/heart-rate", summary="Heart-rate samples (paginated)")
async def heart_rate(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_heart_rate_records)(user_id, current, size)


@router.get("/sleep", summary="Sleep records (paginated)")
async def sleep(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_sleep_records)(user_id, current, size)


@router.get("/steps", summary="Daily step records (paginated)")
async def steps(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_step_records)(user_id, current, size)


@router.get("/blood-oxygen", summary="SpO2 samples (paginated)")
async def blood_oxygen(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_blood_oxygen_records)(user_id, current, size)


@router.get("/stress", summary="Stress samples (paginated)")
async def stress(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_stress_records)(user_id, current, size)


@router.get("/temperature", summary="Body-temperature samples (paginated)")
async def temperature(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_temperature_records)(user_id, current, size)


# ── Manual behavior logs ──────────────────────────────────────────

@router.get("/diet", summary="Meal/diet entries (paginated)")
async def diet(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_diet_records)(user_id, current, size)


@router.get("/sport", summary="Exercise records (paginated)")
async def sport(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_sport_records)(user_id, current, size)


@router.get("/drug-records", summary="Medication intake records (paginated)")
async def drug(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_drug_records)(user_id, current, size)


# ── Write endpoints (代客录入 / 营养师手动) ────────────────────────────
# All routes below mutate iCan state. Payloads are passthrough dicts -- the
# caller (LLM tool / agent) builds the SCRM-shaped body. Field hints live in
# the IcanClient docstrings.

PayloadDep = Annotated[dict[str, Any], Body(...)]


@write_router.post("/diet", summary="Save diet record (create or update)")
async def write_diet(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_diet_record)(payload)


@write_router.post("/diet/comment", summary="Add coach comment to a diet record")
async def write_diet_comment(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_diet_record_comment)(payload)


@write_router.delete("/diet/{record_id}", summary="Delete a diet record")
async def delete_diet(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_diet_record)(record_id)


@write_router.post("/sport", summary="Save sport record (create or update)")
async def write_sport(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_sport_record)(payload)


@write_router.delete("/sport/{record_id}", summary="Delete a sport record")
async def delete_sport(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_sport_record)(record_id)


@write_router.post("/drug", summary="Save drug/insulin record (v1)")
async def write_drug(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_drug_record)(payload)


@write_router.put("/drug", summary="Update drug record (v2 endpoint)")
async def update_drug(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_drug_record_v2)(payload)


@write_router.delete("/drug/{record_id}", summary="Delete a drug record")
async def delete_drug(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_drug_record)(record_id)


@write_router.delete("/drug-insulin/{record_id}", summary="Delete an insulin record")
async def delete_drug_insulin(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_drug_insulin)(record_id)


@write_router.post(
    "/indicator",
    summary="Add an indicator reading (体重/血压/血脂/HbA1c/...)",
    description="Set indicatorId per kind. Use 1=血糖, 15=身体测量, etc.",
)
async def write_indicator(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.add_indicator_data)(payload)


@write_router.put("/indicator", summary="Update an indicator reading (must include id)")
async def update_indicator(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_indicator_data)(payload)


@write_router.delete("/indicator/{record_id}", summary="Delete an indicator reading")
async def delete_indicator(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_indicator_data)(record_id)


@write_router.post(
    "/glucose-standard",
    summary="Set personalised glucose target ranges for a user",
)
async def write_glucose_standard(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_glucose_user_standard)(payload)


@write_router.post("/ogtt", summary="Submit an OGTT result row")
async def write_ogtt(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.submit_ogtt)(payload)


@write_router.post("/ogtt/precision", summary="Save additional OGTT precision points")
async def write_ogtt_precision(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_ogtt_precision)(payload)


@write_router.delete("/ogtt/{record_id}", summary="Delete an OGTT row")
async def delete_ogtt(record_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_ogtt)(record_id)
