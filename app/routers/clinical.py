"""Clinical / case-management endpoints.

Surfaces the data a nutritionist or health manager actually works from:

* Offline clinic visits      -> `GET /users/{uid}/medical-records`
* Active service-pack orders -> `GET /users/{uid}/service-orders`
* Per-order details          -> `GET /orders/{order_id}/...`
* Follow-up logs             -> `GET /users/{uid}/follow-up-logs`
* Service reports            -> `GET /users/{uid}/service-reports`
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ..clients import IcanClient, IcanError, get_ican_client

user_router = APIRouter(prefix="/users/{user_id}", tags=["clinical"])
order_router = APIRouter(prefix="/orders/{order_id}", tags=["clinical"])
write_router = APIRouter(prefix="/writes", tags=["clinical-write"])

PayloadDep = Annotated[dict[str, Any], Body(...)]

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
SIZE = Query(20, ge=1, le=200, description="page size")


# ── User-scoped ──────────────────────────────────────────────────

@user_router.get(
    "/medical-records",
    summary="Offline clinic visits (含病历/检查单图片URL)",
)
async def medical_records(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_medical_records)(user_id, current, size)


@user_router.get(
    "/service-orders",
    summary="Active (unfinished) service-pack orders",
    description=(
        "Returns the orders that drive the rest of the clinical surface. "
        "Use the returned `orderId` against the `/orders/{order_id}/...` "
        "endpoints (nutrition recipe, target effect, etc.)."
    ),
)
async def service_orders(user_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_open_orders)(user_id)


@user_router.get(
    "/service-reports",
    summary="Stage / periodic service reports authored by the team",
)
async def service_reports(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_service_reports)(user_id, current, size)


@user_router.get(
    "/follow-up-logs",
    summary="Health-manager follow-up notes (paginated)",
)
async def follow_up_logs(
    user_id: str, ican: IcanDep, current: int = PAGE, size: int = SIZE
) -> Any:
    return await _wrap(ican.get_followup_log)(user_id, current, size)


# ── Order-scoped ─────────────────────────────────────────────────

@order_router.get(
    "/detail",
    summary="Service-pack order metadata",
)
async def order_detail(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_service_pack_order_detail)(order_id)


@order_router.get(
    "/target-effect",
    summary="Health goals + diagnosed problems for an order",
    description=(
        "`schemeItems[].healthQuestionList` holds the structured problem list "
        "(血糖不达标 / 超重 / 血脂异常 ...). `schemeItems[].answer[]` are the "
        "per-target rows with writable completion fields used for periodic review."
    ),
)
async def target_effect(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_order_target_effect)(order_id)


@order_router.get(
    "/service-summary",
    summary="Free-text service-effect summary blob",
)
async def service_summary(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_order_service_summary)(order_id)


@order_router.get(
    "/nutrition-recipes",
    summary="All nutrition-recipe revisions for the order",
)
async def nutrition_recipes(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_nutrition_recipes)(order_id)


@order_router.get(
    "/nutrition-recipe",
    summary="Currently-effective nutrition recipe (calories / macros / 食材)",
)
async def nutrition_recipe_current(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.get_nutrition_recipe_current)(order_id)


@order_router.post(
    "/refresh-target-indicators",
    summary="Recompute quantitative target indicators (= 手动更新)",
    description=(
        "Triggers the same backend job as the SCRM `手动更新` button. Server "
        "re-pulls the latest CGM / weight / lab values, fills "
        "`startIndicator`/`endIndicator` and the auto-judged `completionStatus` "
        "of every numeric `answer[]` row. Idempotent."
    ),
)
async def refresh_target_indicators(order_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.refresh_target_indicators)(order_id)


# ── Write endpoints (营养师 / 健管师 落字) ─────────────────────────────
# Passthrough payloads. Field hints in IcanClient docstrings.

# ---- nutrition recipe / scheme ----------------------------------------

@write_router.post(
    "/nutrition-recipe",
    summary="Save (create or update) the nutrition recipe for an order",
    description=(
        "Pass `id` to update an existing revision; omit to create a new one. "
        "Body mirrors `GET /orders/{order_id}/nutrition-recipe` shape."
    ),
)
async def save_nutrition_recipe(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_nutrition_recipe)(payload)


@write_router.post("/scheme/from-archive", summary="Auto-generate scheme from archive")
async def scheme_from_archive(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.create_scheme_by_archives)(payload)


@write_router.post("/scheme/{scheme_id}/effective", summary="Activate a scheme")
async def make_scheme_effective(scheme_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.make_scheme_effective)(scheme_id)


@write_router.post("/scheme-health-target", summary="Add a structured health goal")
async def add_health_target(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.add_scheme_health_target)(payload)


@write_router.put("/scheme-health-target", summary="Update a health goal")
async def update_health_target(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_scheme_health_target)(payload)


@write_router.delete("/scheme-health-target/{target_id}", summary="Delete a health goal")
async def delete_health_target(target_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.delete_scheme_health_target)(target_id)


@write_router.post("/scheme-service-team", summary="Save service team for an order")
async def save_service_team(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_scheme_service_team)(payload)


# ---- service-effect / target completion (复盘判定) --------------------

@write_router.post(
    "/order-service-effect",
    summary="Write qualitative goal completion / improvement / judgement",
    description=(
        "Manual companion to `refresh-target-indicators`. Lets the agent fill "
        "the `completionStatus / completionText / ameliorateText / judgeText` "
        "fields shown in the `复盘` UI."
    ),
)
async def write_service_effect(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_order_service_effect)(payload)


@write_router.post("/order-target", summary="Update an order's stage-level target row")
async def write_order_target(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_order_target)(payload)


# ---- reports ----------------------------------------------------------

@write_router.post("/reports", summary="Create a draft service report")
async def write_report(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_report)(payload)


@write_router.put("/reports", summary="Update a draft service report")
async def update_report(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_report)(payload)


@write_router.post("/reports/{report_id}/effective", summary="Publish a report")
async def make_report_effective(report_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.make_report_effective)(report_id)


@write_router.post(
    "/report-interpret",
    summary="Generate a report interpretation (CGM 周报解读 等)",
)
async def add_interpret(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.add_report_interpret)(payload)


@write_router.put("/report-interpret", summary="Update an existing interpretation")
async def update_interpret(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_report_interpret)(payload)


@write_router.post("/report-consult", summary="Create a 会诊 / 咨询 record")
async def add_consult(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.add_report_consult)(payload)


@write_router.put("/report-consult/visit", summary="Mark a consult as visited")
async def update_consult_visit(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_report_consult_visit)(payload)


# ---- follow-up & medical record --------------------------------------

@write_router.post("/follow-up-log", summary="Create a 跟进记录")
async def add_followup(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.add_followup_log)(payload)


@write_router.put("/follow-up-log", summary="Update a 跟进记录 (must include id)")
async def update_followup(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.update_followup_log)(payload)


@write_router.post("/medical-record", summary="Save offline-clinic-visit record")
async def save_medical(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_user_medical_record)(payload)


# ---- service-pack chores ---------------------------------------------

@write_router.put("/service-pack/phone", summary="Change service phone")
async def change_phone(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.change_service_pack_phone)(payload)


@write_router.put("/service-pack/group-name", summary="Change service group name")
async def set_group_name(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.set_service_group_name)(payload)


# ---- work tasks ------------------------------------------------------

@write_router.post("/work-job", summary="Create or update a work-job")
async def write_work_job(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_work_job)(payload)


@write_router.delete("/work-job/{job_id}", summary="Delete a work-job")
async def delete_work_job(job_id: str, ican: IcanDep) -> Any:
    return await _wrap(ican.remove_work_job)(job_id)


@write_router.post("/work-order/return-visit", summary="Create a 回访 work-order")
async def write_return_visit(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.save_return_visit_work_order)(payload)


@write_router.post("/work-order-plan", summary="Submit a work-order plan")
async def write_work_plan(payload: PayloadDep, ican: IcanDep) -> Any:
    return await _wrap(ican.submit_work_order_plan)(payload)
