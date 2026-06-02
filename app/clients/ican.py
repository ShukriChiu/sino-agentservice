"""
iCan SCRM (https://ican.sinocare.com) async client.

Auth: a single header `sino-auth: <JWT>`. JWT comes from the `TOKEN` cookie of a
logged-in browser session (URL-decoded). Token TTL ~24h.

All endpoints below were captured from the production SPA via Chrome DevTools.
Successful responses share the shape: {code: 200, success: true, data: ..., msg, ts}.
Sensitive-data endpoints additionally accept a `sourceDescr` audit field.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from ..auth.token_provider import SinoTokenProvider
from ..config import Settings, get_settings

log = logging.getLogger(__name__)


class IcanError(RuntimeError):
    def __init__(self, code: int, msg: str, path: str):
        super().__init__(f"iCan {path} -> code={code} msg={msg}")
        self.code = code
        self.msg = msg
        self.path = path


class IcanClient:
    """Thin async client around iCan SCRM HTTP API.

    All `get_*` / `find_*` methods return the unwrapped `data` field on success
    and raise `IcanError` on `code != 200`. Network errors propagate as
    `httpx.HTTPError`.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        token: str | None = None,
        token_provider: SinoTokenProvider | None = None,
    ):
        self.settings = settings or get_settings()
        self._token_provider = token_provider
        self._static_token = token
        if not self._token_provider and not (self._static_token or self.settings.ican_token):
            log.warning("IcanClient initialized without token; calls will 401")
        self._client = httpx.AsyncClient(
            base_url=self.settings.ican_base_url,
            headers={
                "content-type": "application/json",
                "accept": "application/json",
            },
            timeout=self.settings.request_timeout_s,
        )

    async def _auth_header(self) -> dict[str, str]:
        if self._token_provider:
            tok = await self._token_provider.get_token()
        else:
            tok = self._static_token or self.settings.ican_token
        return {"sino-auth": tok}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "IcanClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    # ---- core helpers ----------------------------------------------------

    async def _get(self, path: str, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        headers = await self._auth_header()
        r = await self._client.get(path, params=params, headers=headers)
        return self._unwrap(path, r)

    async def _post(self, path: str, json: dict[str, Any] | None = None) -> Any:
        headers = await self._auth_header()
        r = await self._client.post(path, json=json or {}, headers=headers)
        return self._unwrap(path, r)

    @staticmethod
    def _unwrap(path: str, r: httpx.Response) -> Any:
        # Some iCan write endpoints return HTTP 4xx/5xx but still encode the
        # business error in the standard {code, msg, success, data} envelope.
        # Prefer that to raise_for_status() so callers get an actionable msg.
        try:
            body = r.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and "code" in body:
            if body.get("success") and body.get("code") in (200, 0):
                return body.get("data")
            raise IcanError(body.get("code", r.status_code), body.get("msg", ""), path)
        r.raise_for_status()
        return body

    # ---- staff (current logged-in user) ----------------------------------

    async def get_current_staff(self) -> dict[str, Any]:
        """Logged-in staff profile (account, orgId, departId, roleIds, ext)."""
        return await self._get("/api/sino-system/v1/person/detail-user")

    async def get_role_info(self) -> dict[str, Any]:
        return await self._get("/api/sino-system/v1/menu/role-info")

    # ---- user lookup -----------------------------------------------------

    async def search_users(
        self, key_word: str, current: int = 1, size: int = 10
    ) -> dict[str, Any]:
        """Fuzzy search by name / nickname / phone / SN.

        WARNING: backed by a 17M-row table. Always pair vague keywords (names)
        with extra filters or a small `size`.
        """
        return await self._post(
            "/api/sino-user/v1/user/page-user",
            {"keyWord": key_word, "current": current, "size": size},
        )

    async def find_user_by_phone(self, phone: str) -> dict[str, Any] | None:
        """Resolve a plaintext phone to a single user record (or None)."""
        page = await self.search_users(phone, size=10)
        records = page.get("records") or []
        masked = phone[:3] + "****" + phone[-4:] if len(phone) == 11 else None
        for rec in records:
            if rec.get("phone") == masked:
                return rec
        return records[0] if len(records) == 1 else None

    async def get_user_id_by_phone(self, phone: str) -> str | None:
        rec = await self.find_user_by_phone(phone)
        return rec["id"] if rec else None

    # ---- user data fragments --------------------------------------------

    async def get_user_info(self, user_id: str) -> dict[str, Any]:
        """Basic profile: name, sex, age, phone(masked), bmi, diabeteType, ..."""
        return await self._get(
            "/api/sino-user/v1/query-user/get-info", userId=user_id
        )

    async def get_user_view_info(self, user_id: str) -> dict[str, Any]:
        """Aggregated basicView + healthView (complications, allergies, family hx)."""
        return await self._get(
            "/api/sino-user/v1/user/get-view-info", userId=user_id
        )

    async def get_qw_customer(self, user_id: str) -> list[dict[str, Any]]:
        """WeWork (qiwei) customer bindings."""
        return await self._get(
            "/api/sino-customer/v1/qw-customer/get-person-by-userId",
            userId=user_id,
        )

    async def get_diet(self, user_id: str) -> dict[str, Any] | None:
        return await self._get(
            "/api/sino-health/dietRecordForHealth/get-view-diet", userId=user_id
        )

    async def get_sport(self, user_id: str) -> dict[str, Any] | None:
        return await self._get(
            "/api/sino-health/sportRecordForHealth/get-view-sport", userId=user_id
        )

    async def get_health_other(self, user_id: str) -> dict[str, Any]:
        """Weight / BMI / waistline / HbA1c / BP / UA / four-checks summary."""
        return await self._get(
            "/api/sino-health/detectionDataForHealth/get-view-health-other",
            userId=user_id,
        )

    async def get_glucose(self, user_id: str) -> dict[str, Any]:
        """CGM + finger-prick glucose summary."""
        return await self._get(
            "/api/sino-health/detectionDataForHealth/get-view-health-glucose",
            userId=user_id,
        )

    # ---- CGM (continuous glucose monitor) -------------------------------
    #
    # The SCRM SPA loads this in three layers:
    #   1. `meal-time-top`  -> current value + sensor wear status (top card)
    #   2. `data-time-date` -> available dates for the active sensor
    #   3. `data-time-list` -> time-series points (`pointList`) + per-day stats
    #
    # `pointList` items look like {"time": "<ms ts string>", "value": <mmol/L>}.
    # Sample cadence is ~3 minutes. The same staff JWT used everywhere else
    # works here -- this is NOT C-side data behind a separate token.

    async def get_cgm_top(self, user_id: str) -> dict[str, Any]:
        """Current glucose + sensor lifecycle (model, productCode, usedTime).

        Returns e.g. {value: 7.1, dataTime: "...", trend: 0,
        usedTime: "9天19小时", topStatus: 2, model: "CGM i6", ...}.
        `topStatus` 2 == sensor active.
        """
        return await self._get(
            "/api/sino-health/v1/cgm-analysis/meal-time-top", userId=user_id
        )

    async def get_user_device(self, user_id: str) -> dict[str, Any]:
        """Active CGM device details: SN, model, status (1=in use), start/end."""
        return await self._get(
            "/api/sino-device/v1/user-device/detail-health", userId=user_id
        )

    async def get_device_statistics(self, user_id: str) -> dict[str, Any]:
        """Device totals across the user's lifetime (totalActive, normalNum,
        afterSaleNum, exchangNum, ...)."""
        return await self._get(
            "/api/sino-device/v1/user-device/device-statistics", userId=user_id
        )

    async def list_user_cgm_devices(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> list[dict[str, Any]]:
        """All CGM devices ever bound to the user (active + ended), flattened.

        The upstream returns a parent/child tree where after-sale replacements
        nest under their predecessor. We flatten so each physical sensor shows
        up exactly once with its own SN, status, wear window and duration.

        Note: the staff API only exposes aggregated metadata for past sensors
        (SN, status, wear duration). Raw per-sample `pointList` is only
        available for the *currently active* sensor via `get_cgm_data`.
        """
        page = await self._get(
            "/api/sino-device/v1/user-device/list-cgm-relation",
            userId=user_id,
            current=current,
            size=size,
        )
        records = (page or {}).get("records") or []
        seen: set[str] = set()
        flat: list[dict[str, Any]] = []

        def _emit(rec: dict[str, Any]) -> None:
            sn = rec.get("deviceSn")
            if not sn or sn in seen:
                return
            seen.add(sn)
            flat.append(
                {
                    "device_sn": sn,
                    "model": rec.get("productCodeKeyName") or rec.get("model"),
                    "status": rec.get("status"),
                    "status_name": rec.get("statusName"),
                    "is_active": rec.get("status") == 1,
                    "valid_days": rec.get("validDays"),
                    "wear_time": rec.get("wearTime"),
                    "wear_days": rec.get("wearDays"),
                    "wear_hours": rec.get("wearHour"),
                    "detection_start": rec.get("detectionStartTime"),
                    "detection_end": rec.get("detectionEndTime"),
                    "goods_type": rec.get("deviceGoodsTypeName"),
                    "before_device_sn": rec.get("beforeDeviceSn") or None,
                    "calibrate_num": rec.get("calibrateNum"),
                    "max_cgm_data_time": rec.get("maxCgmDataTime"),
                }
            )

        for rec in records:
            _emit(rec)
            for child in rec.get("childList") or []:
                _emit(child)

        flat.sort(key=lambda d: d.get("detection_start") or "", reverse=True)
        return flat

    async def get_cgm_dates(self, user_id: str) -> list[dict[str, Any]]:
        """All dates the user has CGM data for, newest first.

        Each entry: {date, deviceSn, isHave, isDecode}. Use to drive the date
        argument of `get_cgm_data` -- you must pick dates that exist on the
        active sensor or you'll get an empty `pointList`.
        """
        return await self._get(
            "/api/sino-health/v1/cgm-analysis/data-time-date", userId=user_id
        )

    async def get_cgm_data(
        self, user_id: str, dates: list[str]
    ) -> list[dict[str, Any]]:
        """Per-date CGM time-series + analytics (TIR/TAR/TBR, mean, CV...).

        `dates` are "YYYY-MM-DD"; up to ~7 per call is comfortable.
        Each returned entry has a `pointList` of raw samples.
        """
        return await self._post(
            "/api/sino-health/v1/cgm-analysis/data-time-list",
            {"userId": user_id, "dates": list(dates)},
        )

    async def get_cgm_meal_time(self, user_id: str) -> dict[str, Any]:
        """Meal-window CGM analytics (post-breakfast/lunch/dinner peaks etc)."""
        return await self._get(
            "/api/sino-health/v1/cgm-analysis/meal-time", userId=user_id
        )

    async def get_cgm_detail_time(self, user_id: str) -> dict[str, Any]:
        """Active-sensor CGM time series (SPA 'detail' tab).

        Unlike `get_cgm_sensor_report` (evaluation report for ended sensors),
        this endpoint returns continuous samples while a sensor is still worn.
        """
        return await self._get(
            "/api/sino-health/v1/cgm-report/detail-time", userId=user_id
        )

    async def get_cgm_sensor_report(
        self, user_id: str, device_sn: str
    ) -> dict[str, Any]:
        """Full CGM evaluation report for ANY sensor (active or ended).

        This is the only path we've found that exposes raw `pointList` for
        historical sensors. Returns `data.analysis.cgmDetail.daily.dailyList[i].pointList`
        plus AGP percentiles, hyper/hypo events, hourly aggregates, indices.

        Use `list_user_cgm_devices` first to enumerate `device_sn` values.
        Response is large (100KB-300KB JSON).
        """
        return await self._get(
            "/api/sino-assess/v1/reports/device-time",
            userId=user_id,
            deviceSn=device_sn,
        )

    # ── Wearable / sample-record streams (HR, sleep, steps, SpO2…) ──

    async def _sample_record(
        self, kind: str, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        return await self._get(
            f"/api/sino-health/v1/sample-record/page-{kind}",
            userId=user_id,
            current=current,
            size=size,
        )

    async def get_heart_rate_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated heart-rate samples (from wearable devices)."""
        return await self._sample_record("heart", user_id, current, size)

    async def get_sleep_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated sleep records (per night, with stages if device supports)."""
        return await self._get(
            "/api/sino-health/v1/sleep-record/page",
            userId=user_id,
            current=current,
            size=size,
        )

    async def get_step_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated daily step counts."""
        return await self._get(
            "/api/sino-health/v1/step-record/page-record",
            userId=user_id,
            current=current,
            size=size,
        )

    async def get_blood_oxygen_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated SpO2 samples."""
        return await self._sample_record("blood-oxygen", user_id, current, size)

    async def get_stress_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated stress index samples."""
        return await self._sample_record("stress", user_id, current, size)

    async def get_temperature_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated body-temperature samples."""
        return await self._sample_record("temperature", user_id, current, size)

    # ── Behavior records (manually logged: meals, exercise, drugs) ──

    async def get_diet_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated meal/diet entries (food, portion, time)."""
        return await self._post(
            "/api/sino-health/dietRecordForHealth/getDietRecordListForHealth",
            {"userId": user_id, "current": current, "size": size},
        )

    async def get_sport_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated exercise/sport records (type, duration, intensity)."""
        return await self._post(
            "/api/sino-health/sportRecordForHealth/getSportRecordListForHealth",
            {"userId": user_id, "current": current, "size": size},
        )

    async def get_drug_records(
        self, user_id: str, current: int = 1, size: int = 50
    ) -> dict[str, Any]:
        """Paginated medication intake records."""
        return await self._post(
            "/api/sino-health/drugRecordForHealth/getDrugRecordListForHealth",
            {"userId": user_id, "current": current, "size": size},
        )

    async def get_cgm_sensor_points(
        self, user_id: str, device_sn: str
    ) -> dict[str, Any]:
        """Per-day raw `pointList` for one sensor SN.

        Ended sensors: evaluation report (`device-time`) with full history.
        Active / in-progress sensors: that report is often empty; we fall back
        to `data-time-date` + `data-time-list` (partial sync only).
        """
        report = await self.get_cgm_sensor_report(user_id, device_sn)
        analysis = (report or {}).get("analysis") or {}
        cgm_detail = analysis.get("cgmDetail") or {}
        daily = (cgm_detail.get("daily") or {}).get("dailyList") or []
        days = [
            {
                "date": d.get("date"),
                "valCnt": d.get("valCnt"),
                "tir": d.get("tir"),
                "tar": d.get("tar"),
                "tbr": d.get("tbr"),
                "points": d.get("pointList") or [],
            }
            for d in daily
            if d.get("pointList")
        ]
        total = sum(len(d["points"]) for d in days)
        if total > 0:
            return {
                "device_sn": device_sn,
                "start_date": report.get("startTime"),
                "end_date": report.get("endTime"),
                "days": days,
                "total_points": total,
                "source": "sensor_report",
            }

        return await self._get_cgm_sensor_points_from_dates(
            user_id, device_sn, report
        )

    async def _get_cgm_sensor_points_from_dates(
        self,
        user_id: str,
        device_sn: str,
        report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fallback for wearing sensors: pull whatever `data-time-list` exposes."""
        devices = await self.list_user_cgm_devices(user_id)
        dev = next(
            (d for d in (devices or []) if d.get("device_sn") == device_sn),
            None,
        )
        is_active = bool(dev and dev.get("is_active"))

        dates_all = await self.get_cgm_dates(user_id)
        date_entries = [
            d for d in (dates_all or []) if d.get("deviceSn") == device_sn
        ]
        dates = sorted({d["date"] for d in date_entries if d.get("date")})

        days: list[dict[str, Any]] = []
        for i in range(0, len(dates), 7):
            chunk = dates[i : i + 7]
            batch = await self.get_cgm_data(user_id, chunk)
            if not batch:
                for dt in chunk:
                    one = await self.get_cgm_data(user_id, [dt])
                    if one:
                        batch = (batch or []) + list(one)
                batch = batch or []
            for day in batch:
                points = day.get("pointList") or []
                if not points:
                    continue
                days.append(
                    {
                        "date": day.get("date"),
                        "valCnt": day.get("valCnt") or len(points),
                        "tir": day.get("tir"),
                        "tar": day.get("tar"),
                        "tbr": day.get("tbr"),
                        "points": points,
                    }
                )

        days.sort(key=lambda d: d.get("date") or "")
        total = sum(len(d["points"]) for d in days)

        start = (
            (dev or {}).get("detection_start")
            or (report or {}).get("startTime")
            or (days[0]["date"] if days else "")
        )
        end = (dev or {}).get("detection_end") or (report or {}).get("endTime") or ""

        out: dict[str, Any] = {
            "device_sn": device_sn,
            "start_date": start,
            "end_date": end,
            "days": days,
            "total_points": total,
            "source": "data_time_list",
            "is_active": is_active,
        }
        if is_active:
            out["partial"] = True
            if total == 0:
                out["note"] = (
                    "佩戴中的传感器尚未生成评估报告，且 iCan 实时接口暂未同步"
                    "完整 pointList。请查看右侧「最新读数」，或切换至已结束的"
                    "历史传感器查看完整图谱。"
                )
            else:
                out["note"] = (
                    "佩戴中的传感器评估报告尚未生成，当前仅展示 iCan 已同步的"
                    f"部分采样点（{total} 个）。完整连续图谱需等传感器结束监测后"
                    "生成，或通过 MongoDB/scrm-mcp 查询。"
                )
        return out

    async def get_glucose_list(
        self, user_id: str, current: int = 1, size: int = 20
    ) -> dict[str, Any]:
        """Paginated finger-prick / manual glucose readings.

        `glucose` is encoded as "<value>#<status>" (status: 1 hypo, 2 normal,
        3 hyper, ...). Use `get_cgm_data` for sensor-level samples.
        """
        return await self._post(
            "/api/sino-health/detectionDataForHealth/getIndicatorDataListForHealth",
            {
                "userId": user_id,
                "indicatorId": "1",
                "current": current,
                "size": size,
            },
        )

    async def get_glucose_form(
        self, user_id: str, begin: str, end: str
    ) -> Any:
        """Manual glucose entries inside [begin, end] (YYYY-MM-DD)."""
        return await self._post(
            "/api/sino-health/detectionDataForHealth/getGluDataFormListForHealth",
            {
                "userId": user_id,
                "testTimeBegin": begin,
                "testTimeEnd": end,
            },
        )

    async def get_cgm_latest(self, user_id: str) -> dict[str, Any]:
        """Convenience: 'is the sensor on right now and what's the latest reading?'

        Bundles `meal-time-top` + `user-device/detail-health` and derives
        `wearing` (bool) + a flat `last_value` block. Designed for the
        common AI-agent prompt 'how's their blood sugar right now?'.
        """
        top, device = await asyncio.gather(
            self.get_cgm_top(user_id),
            self.get_user_device(user_id),
            return_exceptions=True,
        )
        out: dict[str, Any] = {"user_id": user_id}
        if isinstance(top, Exception):
            out["top_error"] = f"{type(top).__name__}: {top}"
            top = {}
        if isinstance(device, Exception):
            out["device_error"] = f"{type(device).__name__}: {device}"
            device = {}
        out["wearing"] = bool(device and device.get("status") == 1)
        out["device"] = device or None
        out["last_value"] = (
            {
                "value_mmol": top.get("value"),
                "data_time": top.get("dataTime"),
                "trend": top.get("trend"),
                "minutes_ago": top.get("minute"),
                "used_time": top.get("usedTime"),
            }
            if top
            else None
        )
        out["sensor_status"] = top.get("topStatus") if top else None
        return out

    async def get_food_scheme(self, user_id: str) -> dict[str, Any] | None:
        return await self._get(
            "/api/sino-assess/v1/scheme-answer/get-view-food-scheme", userId=user_id
        )

    async def get_drug(self, user_id: str) -> dict[str, Any] | None:
        return await self._get(
            "/api/sino-user/v1/query-user/get-drug-front-view", userId=user_id
        )

    async def get_tags(self, user_id: str) -> list[dict[str, Any]]:
        """Full tag tree (categories -> groups -> tags). `isMark==1` means applied."""
        return await self._get(
            "/api/sino-portrait/v1/tag/get-tree", userId=user_id
        )

    async def get_marked_tags(self, user_id: str) -> list[str]:
        """Convenience: flat list of `category/group/tag` for tags actually applied."""
        tree = await self.get_tags(user_id)
        out: list[str] = []
        for cat in tree or []:
            for g in cat.get("groupList") or []:
                for t in g.get("tagList") or []:
                    if t.get("isMark"):
                        out.append(
                            f"{cat.get('categoryName')}/{g.get('groupName')}/{t.get('tagName')}"
                        )
        return out

    async def get_open_orders(self, user_id: str) -> list[dict[str, Any]]:
        return await self._get(
            "/api/sino-order/v1/service-pack-order/get-unfinish-pack-order-list",
            userId=user_id,
        )

    async def get_order_history(
        self, user_id: str, current: int = 1, size: int = 20
    ) -> dict[str, Any]:
        return await self._get(
            "/api/sino-order/v1/service-pack-order/view-list",
            userId=user_id,
            current=current,
            size=size,
        )

    async def get_followup_log(
        self, user_id: str, current: int = 1, size: int = 20
    ) -> dict[str, Any]:
        return await self._post(
            "/api/sino-work/v1/followup-log/page",
            {"userId": user_id, "current": current, "size": size},
        )

    # ---- clinical: offline visits, prescriptions, target tracking --------

    async def get_medical_records(
        self, user_id: str, current: int = 1, size: int = 20
    ) -> dict[str, Any]:
        """Paginated offline clinic visits.

        Each record carries: `visitTime`, `type`/`typeName` (1=门诊),
        `medicalOrgName` (医院), `deptName`, `doctorName`, `diagnosis`,
        `diseaseDesc`, `cardNo`, `creator` (录入健管师), and crucially
        `medicalInfoPhoto` -- the OSS URL of the scanned 病历/检查单.
        Most structured fields are typically empty; the photo holds the
        actual diagnostic content (run OCR/VLM if needed).
        """
        return await self._post(
            "/api/sino-work/v1/user-medical-record/page",
            {"userId": user_id, "current": current, "size": size},
        )

    async def get_service_pack_order_detail(
        self, order_id: str
    ) -> dict[str, Any]:
        """Service-pack order metadata: stage, dates, doctor/manager team."""
        return await self._get(
            "/api/sino-order/v1/service-pack-order/get-order-detail",
            orderId=order_id,
        )

    async def get_order_target_effect(self, order_id: str) -> dict[str, Any]:
        """Goals + outcomes for a service-pack order.

        Returns `schemeItems[]` with `healthQuestionList` (diagnosed problems
        like "血糖不达标"/"超重"/"血脂异常") and `answer[]` (per-target rows:
        `answerTarget`, `period`, plus writable `completionStatus`/`completionText`/
        `ameliorateStatus`/`ameliorateText`/`judgeText` for follow-up scoring).
        """
        return await self._get(
            "/api/sino-order/v1/order-service-effect/get-target-effect",
            orderId=order_id,
        )

    async def get_order_service_summary(self, order_id: str) -> Any:
        """Service-effect summary blob (often empty until manager fills it)."""
        return await self._get(
            "/api/sino-order/v1/order-service-effect/get-servie-summary",
            orderId=order_id,
        )

    async def get_nutrition_recipes(self, order_id: str) -> list[dict[str, Any]]:
        """All nutrition recipes attached to an order (history of revisions)."""
        return await self._get(
            "/api/sino-assess/v1/nutrition-recipe/get-list",
            orderId=order_id,
        )

    async def get_nutrition_recipe_current(self, order_id: str) -> Any:
        """The currently-effective nutrition recipe for an order.

        Returns a `dict` when one recipe is active; may return `list` of revisions
        for some orders.

        Each recipe row contains macro targets:
        - `calories` (kcal/day), `normalNum` (kcal/kg/day)
        - `carbohydrate` / `protein` / `fat` (% of calories) plus `*Num` (份)
        - `oil` (g), `salt` (g), `water` (ml)
        - `fastingDay` / `fastingDayCalories` (intermittent-fast plan)
        - free-text: `nutritionRemark`, `foodSupplement`, `sportNotice`,
          `sleepNotice`, `prescriptionRemark`, `contentSummarize`, `adjustReason`
        - `detailList[]` -- per-meal items (often empty if not filled)
        - `doctorName` (营养医师), `managerNames` (健管师), `applyDate`,
          `observationDuration` (天), `schemeStage`
        """
        return await self._get(
            "/api/sino-assess/v1/nutrition-recipe/get",
            orderId=order_id,
        )

    async def refresh_target_indicators(self, order_id: str) -> Any:
        """Trigger backend to recompute quantitative target indicators for an order.

        Backend re-reads the latest CGM / weight / lab readings, fills in
        `startIndicator` / `endIndicator` and the auto-judged `completionStatus`
        of numeric `answer[]` rows under each `schemeItems[]`. Qualitative fields
        (`completionText`, `ameliorateText`, `judgeText`) still need to be
        written via the `服务报告 / 阶段评估` workflow on the SCRM UI.

        Idempotent. Same call the SPA fires when the staff clicks `手动更新` on
        the 服务包 page.
        """
        return await self._post(
            "/api/sino-assess/v1/scheme-answer-target/update-target-indictor",
            {"orderId": order_id},
        )

    async def get_service_reports(
        self, user_id: str, current: int = 1, size: int = 20
    ) -> dict[str, Any]:
        """Stage / periodic service reports authored by the management team."""
        return await self._post(
            "/api/sino-order/v1/service-report/page",
            {"userId": user_id, "current": current, "size": size},
        )

    # =====================================================================
    # WRITE ENDPOINTS — discovered from SCRM JS bundle. Each is a thin
    # passthrough; callers must build the SCRM-shaped payload. See SCRM UI
    # network capture for canonical request body. The first time you call a
    # new write you'll likely get a clear `code != 200, msg=xxx不能为空` from
    # iCan that tells you exactly which fields are missing.
    # =====================================================================

    # ---- behavior records (替客户录入 / 营养师代填) -----------------------

    async def save_diet_record(self, payload: dict[str, Any]) -> Any:
        """Create or update a meal/diet entry.

        Required-ish fields (from SCRM 添加饮食 form):
            userId, dietType (1早 2午 3晚 4加餐), dietTime "YYYY-MM-DD HH:mm:ss",
            dietList[]: { foodName, foodCount(份/g), foodUnit, foodCategory,
            calorie, carbohydrate, protein, fat },
            remark, dietImgs (OSS urls, optional), beforeGlu/afterGlu (optional).
        Pass `id` to update; omit to create.
        """
        return await self._post(
            "/api/sino-health/dietRecordForHealth/saveDietRecord", payload
        )

    async def save_diet_record_comment(self, payload: dict[str, Any]) -> Any:
        """Append a coach comment to an existing diet record.

        Required: { dietRecordId, comment, commentAccount? }.
        """
        return await self._post(
            "/api/sino-health/dietRecordForHealth/saveDietRecordComment", payload
        )

    async def remove_diet_record(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-health/dietRecordForHealth/removeDietRecord",
            {"id": record_id},
        )

    async def save_sport_record(self, payload: dict[str, Any]) -> Any:
        """Create or update an exercise entry.

        Required-ish: userId, sportTime, sportProjectId or sportName,
        duration(min), intensity, calorie, distance(km, optional),
        beforeGlu/afterGlu (optional), remark.
        Pass `id` to update.
        """
        return await self._post(
            "/api/sino-health/sportRecordForHealth/saveSportRecord", payload
        )

    async def remove_sport_record(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-health/sportRecordForHealth/removeSportRecord",
            {"id": record_id},
        )

    async def save_drug_record(self, payload: dict[str, Any]) -> Any:
        """Create or update a medication / insulin entry (v1 endpoint).

        Required-ish: userId, drugTime, drugList[]: { drugName, dose, unit,
        drugType (口服/注射/外用), insulinType?, frequency? }.
        Pass `id` to update.
        """
        return await self._post(
            "/api/sino-health/v1/drug-record/save-drug-record-new", payload
        )

    async def update_drug_record_v2(self, payload: dict[str, Any]) -> Any:
        """v2 update — used by some 用药 panels."""
        return await self._post("/api/sino-health/v2/drug-record/update", payload)

    async def remove_drug_record(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-health/drugRecordForHealth/removeDrugRecordForHealth",
            {"id": record_id},
        )

    async def remove_drug_insulin(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-health/v1/drug-insulin/remove-record",
            {"id": record_id},
        )

    # ---- indicator data (体征 / 身体测量) --------------------------------

    async def add_indicator_data(self, payload: dict[str, Any]) -> Any:
        """Add a new health-indicator reading.

        Common payload shape (from `getIndicatorDataListForHealth` GETs):
            { userId, indicatorId, testTime, dataSource (1手动 8导入), unit?,
              remark?, deviceSn?, ...indicator-specific fields }
        Indicator field hints:
            - id=1 (血糖):    glucose, foodStatusDict, emotionalStatusName
            - id=15 (身体测量): height, weight, waistline, bmi, bfr, lbm, vf,
                                bmr, hr, bm, sfp, pbw, protein, ol, sw, bt
            - 血压:           dbp (舒张), sbp (收缩), p (心率)
            - 血脂:           tg, tc, hdlc, ldlc
            - 糖化:           gh
            - 酮体:           ket
            - 尿酸:           ua
        """
        return await self._post(
            "/api/sino-health/detectionDataForHealth/addIndicatorDataForHealth",
            payload,
        )

    async def update_indicator_data(self, payload: dict[str, Any]) -> Any:
        """Update an existing indicator reading. Must include `id`."""
        return await self._post(
            "/api/sino-health/detectionDataForHealth/updateIndicatorDataForHealth",
            payload,
        )

    async def remove_indicator_data(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-health/detectionDataForHealth/removeIndicatorDataForHealth",
            {"id": record_id},
        )

    async def save_glucose_user_standard(self, payload: dict[str, Any]) -> Any:
        """Set personalised glucose target ranges for a user.

        Payload typically: { userId, fastingMin/Max, beforeMin/Max,
        afterMin/Max, sleepMin/Max, tirMin/Max, ... } in mmol/L.
        """
        return await self._post(
            "/api/sino-health/glucoseUserStandard/saveGlucoseUserStandardTg",
            payload,
        )

    # ---- OGTT (糖耐量) ---------------------------------------------------

    async def submit_ogtt(self, payload: dict[str, Any]) -> Any:
        """Submit an OGTT (oral glucose tolerance) result row.

        Payload: { userId, testDate, fastingGlu, glu30, glu60, glu120, glu180?,
        insulin0/30/60/120?, cPeptide0/30/60/120?, remark }.
        """
        return await self._post(
            "/api/sino-work/v1/indicator-ogtt/submit", payload
        )

    async def save_ogtt_precision(self, payload: dict[str, Any]) -> Any:
        """Save additional precision points for an existing OGTT."""
        return await self._post(
            "/api/sino-work/v1/indicator-ogtt/save-precision", payload
        )

    async def remove_ogtt(self, record_id: str) -> Any:
        return await self._post(
            "/api/sino-work/v1/indicator-ogtt/remove", {"id": record_id}
        )

    # ---- nutrition recipe / scheme (营养处方) ----------------------------

    async def save_nutrition_recipe(self, payload: dict[str, Any]) -> Any:
        """Create or update a nutrition recipe (营养处方).

        Required-ish (mirrors `nutrition-recipe/get` shape):
            { orderId, userId, calories, normalNum, carbohydrate, carbohydrateNum,
              protein, proteinNum, fat, fatNum, oil, salt, water,
              fastingDay?, fastingDayCalories?,
              detailList[]: { dietTypeName, allDay, breakfast, lunch,
                              dinner, snacks },
              nutritionRemark?, foodSupplement?, sportNotice?, sleepNotice?,
              prescriptionRemark?, contentSummarize?, adjustReason?,
              schemeStage?, observationDuration? }
        Pass `id` to update an existing revision; omit to create new.
        """
        return await self._post(
            "/api/sino-assess/v1/nutrition-recipe/save", payload
        )

    async def add_scheme_health_target(self, payload: dict[str, Any]) -> Any:
        """Add a structured health goal under an order's scheme.

        Payload: { orderId, userId, sugarStage, healthQuestion, answerTarget,
        period, sn, ameliorateText?, remark? }.
        """
        return await self._post(
            "/api/sino-assess/v1/scheme-health-target/add", payload
        )

    async def update_scheme_health_target(self, payload: dict[str, Any]) -> Any:
        """Update an existing health-goal row. Must include `id`."""
        return await self._post(
            "/api/sino-assess/v1/scheme-health-target/update", payload
        )

    async def delete_scheme_health_target(self, target_id: str) -> Any:
        return await self._get(
            "/api/sino-assess/v1/scheme-health-target/delete", id=target_id
        )

    async def save_scheme_service_team(self, payload: dict[str, Any]) -> Any:
        """Create / update the service team on an order.

        Payload: { orderId, mainServerManagerId, serverManagerId (csv ids),
        doctorId, nutritionistId, sellerId }.
        """
        return await self._post(
            "/api/sino-assess/v1/scheme-service-team/save-or-update", payload
        )

    async def create_scheme_by_archives(self, payload: dict[str, Any]) -> Any:
        """Auto-generate a scheme from the user's archive (uses templates)."""
        return await self._post(
            "/api/sino-assess/v1/scheme/create-scheme-by-archives", payload
        )

    async def make_scheme_effective(self, scheme_id: str) -> Any:
        """Activate a draft scheme so it becomes the live one for the order."""
        return await self._post(
            "/api/sino-assess/v1/scheme/effective", {"id": scheme_id}
        )

    # ---- service-effect / target completion (复盘判定) ---------------------

    async def update_order_service_effect(self, payload: dict[str, Any]) -> Any:
        """Write the qualitative completion / improvement / judgement for an
        order's targets.

        This is the manual companion to `refresh_target_indicators` -- it lets
        a nutritionist write the free-text fields the SCRM UI shows in the
        '目标完成 / 改善效果 / 目标判断来源' columns.

        Payload (from SCRM 复盘 form):
            { orderId, schemeItems[]: { id, answer[]: {
                answerId, sn, completionStatus (1已达成 0未达成 -1部分),
                completionText, ameliorateStatus, ameliorateText,
                judgeText, judgeSource, remark } } }
        """
        return await self._post(
            "/api/sino-order/v1/order-service-effect/update-effect", payload
        )

    async def update_order_target(self, payload: dict[str, Any]) -> Any:
        """Update an order's stage-level target row (改阶段目标本身)."""
        return await self._post(
            "/api/sino-order/v1/service-pack-target/update-order-target", payload
        )

    # ---- reports (诊断 / 解读 / 咨询报告) ---------------------------------

    async def save_report(self, payload: dict[str, Any]) -> Any:
        """Create a new stage / periodic service report (draft)."""
        return await self._post(
            "/api/sino-assess/v1/reports/save-report", payload
        )

    async def update_report(self, payload: dict[str, Any]) -> Any:
        """Update a report draft. Must include `id`."""
        return await self._post(
            "/api/sino-assess/v1/reports/update-report", payload
        )

    async def make_report_effective(self, report_id: str) -> Any:
        """Mark a report as effective (publishes to user / pushes notice)."""
        return await self._post(
            "/api/sino-assess/v1/reports/effective", {"id": report_id}
        )

    async def add_report_interpret(self, payload: dict[str, Any]) -> Any:
        """Generate a CGM / health report interpretation (auto-fills via LLM
        backend). Payload: { userId, reportId, interpretType, ... }.
        """
        return await self._post(
            "/api/sino-assess/v1/report-interpret/add-generate", payload
        )

    async def update_report_interpret(self, payload: dict[str, Any]) -> Any:
        return await self._post(
            "/api/sino-assess/v1/report-interpret/update", payload
        )

    async def add_report_consult(self, payload: dict[str, Any]) -> Any:
        """Create a consult / 会诊 record. Payload: { userId, consultType,
        consultTime, doctorId, content, ... }."""
        return await self._post(
            "/api/sino-assess/v1/report-consult/add", payload
        )

    async def update_report_consult_visit(self, payload: dict[str, Any]) -> Any:
        """Mark a consult as visited / completed."""
        return await self._post(
            "/api/sino-assess/v1/report-consult/update-visit", payload
        )

    # ---- follow-up & medical record (跟进 + 病历) -------------------------

    async def add_followup_log(self, payload: dict[str, Any]) -> Any:
        """Create a 跟进记录 (health-manager follow-up note).

        Payload (大表单):
            { userId, followType, followTime, followAccount,
              basicInfo: { ... }, healthHistory: { ... },
              medication: { ... }, lifestyle: { ... },
              imgUrls?[], voiceUrl?, remark? }
        """
        return await self._post(
            "/api/sino-work/v1/followup-log/add", payload
        )

    async def update_followup_log(self, payload: dict[str, Any]) -> Any:
        """Update a 跟进记录. Must include `id`."""
        return await self._post(
            "/api/sino-work/v1/followup-log/update", payload
        )

    async def save_user_medical_record(self, payload: dict[str, Any]) -> Any:
        """Create or update an offline-clinic-visit medical record.

        Payload: { userId, visitDate, hospital, department, doctor,
        diagnosis, prescription, medicalInfoPhoto (OSS url csv),
        followUpAdvice, remark }. Pass `id` to update.
        """
        return await self._post(
            "/api/sino-work/v1/user-medical-record/save", payload
        )

    # ---- service-pack chores (服务包配置 — 群名/手机) ---------------------

    async def change_service_pack_phone(self, payload: dict[str, Any]) -> Any:
        """Payload: { id (orderId), servicePhone }."""
        return await self._post(
            "/api/sino-order/v1/service-pack-order/change-service-phone", payload
        )

    async def set_service_group_name(self, payload: dict[str, Any]) -> Any:
        """Payload: { id (orderId), serviceGroupName }."""
        return await self._post(
            "/api/sino-order/v1/service-pack-order/set-service-group-name", payload
        )

    # ---- work tasks (工单 / 任务) ----------------------------------------

    async def save_work_job(self, payload: dict[str, Any]) -> Any:
        """Create / update a generic work-job. Pass `id` to update."""
        return await self._post(
            "/api/sino-work/v1/work-job/save", payload
        )

    async def remove_work_job(self, job_id: str) -> Any:
        return await self._post(
            "/api/sino-work/v1/work-job/remove", {"id": job_id}
        )

    async def save_return_visit_work_order(self, payload: dict[str, Any]) -> Any:
        """Create a return-visit (回访) work order."""
        return await self._post(
            "/api/sino-work/v1/work-order/save-return-visit-work", payload
        )

    async def submit_work_order_plan(self, payload: dict[str, Any]) -> Any:
        return await self._post(
            "/api/sino-work/v1/work-order-plan/submit", payload
        )

    # ---- notifications / push (消息推送) ---------------------------------

    async def push_message_now(self, payload: dict[str, Any]) -> Any:
        """Trigger an immediate push to one or more users.

        Payload: { messageTypeId, userIds[], title, content,
        templateData?: {...}, channel? (1站内信 2小程序 3短信 ...) }.
        """
        return await self._post(
            "/api/sino-notice/v1/push/push-now", payload
        )

    async def submit_push(self, payload: dict[str, Any]) -> Any:
        """Create a scheduled / template push (will be sent later)."""
        return await self._post(
            "/api/sino-notice/v1/push/submit", payload
        )

    async def remove_push(self, push_id: str) -> Any:
        return await self._post(
            "/api/sino-notice/v1/push/remove", {"id": push_id}
        )

    async def get_event_list(self, user_id: str | None = None) -> Any:
        params = {"userId": user_id} if user_id else {}
        return await self._get("/api/sino-archives/report/event/list", **params)

    # ---- sensitive: phone unmask (audited) -------------------------------

    async def get_user_phone(
        self, user_id: str, source_descr: str | None = None
    ) -> str:
        """Unmask the phone for a user. Server records an audit trail keyed by the
        JWT subject + `sourceDescr`. Pass a meaningful, traceable source string.
        """
        data = await self._get(
            "/api/sino-go-user/api/v1/user/get-user-phone",
            userId=user_id,
            sourceDescr=source_descr or self.settings.ican_default_source,
        )
        return data["phone"]

    # ---- aggregate -------------------------------------------------------

    async def get_user_full(self, user_id: str) -> dict[str, Any]:
        """Fan out all non-sensitive endpoints in parallel and merge.

        Per-fragment failures are captured under `_errors` instead of raising,
        so a partial outage in one upstream service doesn't fail the whole call.
        """
        tasks: dict[str, Any] = {
            "info": self.get_user_info(user_id),
            "view": self.get_user_view_info(user_id),
            "qw_customer": self.get_qw_customer(user_id),
            "diet": self.get_diet(user_id),
            "sport": self.get_sport(user_id),
            "health_other": self.get_health_other(user_id),
            "glucose": self.get_glucose(user_id),
            "food_scheme": self.get_food_scheme(user_id),
            "drug": self.get_drug(user_id),
            "marked_tags": self.get_marked_tags(user_id),
            "open_orders": self.get_open_orders(user_id),
            "order_history": self.get_order_history(user_id),
            "followup_log": self.get_followup_log(user_id),
            "cgm_latest": self.get_cgm_latest(user_id),
        }
        keys = list(tasks)
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        out: dict[str, Any] = {"user_id": user_id, "_errors": {}}
        for k, v in zip(keys, results):
            if isinstance(v, Exception):
                out["_errors"][k] = f"{type(v).__name__}: {v}"
                out[k] = None
            else:
                out[k] = v
        return out

    async def get_user_full_by_phone(self, phone: str) -> dict[str, Any] | None:
        rec = await self.find_user_by_phone(phone)
        if not rec:
            return None
        full = await self.get_user_full(rec["id"])
        full["_match"] = rec
        return full


# ---- FastAPI dependency --------------------------------------------------

async def get_ican_client() -> IcanClient:
    """FastAPI dependency. Per-request client; token from global TokenProvider."""
    from ..auth.token_provider import get_token_provider

    client = IcanClient(token_provider=get_token_provider())
    try:
        yield client
    finally:
        await client.aclose()
