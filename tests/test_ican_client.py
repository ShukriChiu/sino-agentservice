import httpx
import pytest
import respx

from app.clients.ican import IcanClient, IcanError
from app.config import Settings


@pytest.fixture
def settings():
    return Settings(ican_token="dummy-jwt", ican_base_url="https://ican.test")


@pytest.fixture
async def client(settings):
    c = IcanClient(settings=settings)
    try:
        yield c
    finally:
        await c.aclose()


@respx.mock
async def test_find_user_by_phone(client):
    respx.post("https://ican.test/api/sino-user/v1/user/page-user").respond(
        200,
        json={
            "code": 200, "success": True, "msg": "ok", "ts": 0,
            "data": {
                "records": [{"id": "uid-1", "phone": "131****1334"}],
                "total": 1, "current": 1, "size": 10, "pages": 1,
            },
        },
    )
    rec = await client.find_user_by_phone("13100311334")
    assert rec["id"] == "uid-1"


@respx.mock
async def test_marked_tags_flatten(client):
    respx.get("https://ican.test/api/sino-portrait/v1/tag/get-tree").respond(
        200,
        json={"code": 200, "success": True, "msg": "ok", "ts": 0, "data": [
            {"categoryName": "公共", "groupList": [
                {"groupName": "性别", "tagList": [
                    {"tagName": "男", "isMark": 1},
                    {"tagName": "女", "isMark": 0},
                ]},
            ]},
        ]},
    )
    tags = await client.get_marked_tags("uid-1")
    assert tags == ["公共/性别/男"]


@respx.mock
async def test_unauthorized_raises(client):
    respx.get("https://ican.test/api/sino-system/v1/person/detail-user").respond(
        200, json={"code": 401, "success": False, "msg": "UNAUTHORIZED", "data": None, "ts": 0},
    )
    with pytest.raises(IcanError) as ei:
        await client.get_current_staff()
    assert ei.value.code == 401


@respx.mock
async def test_get_user_full_partial_failure(client):
    base = "https://ican.test/api"
    ok = {"code": 200, "success": True, "msg": "", "ts": 0, "data": {"hello": 1}}
    respx.get(f"{base}/sino-user/v1/query-user/get-info").respond(200, json=ok)
    respx.get(f"{base}/sino-user/v1/user/get-view-info").respond(500)
    # Stub remainder with an "ok" response so gather completes
    for path in [
        "/sino-customer/v1/qw-customer/get-person-by-userId",
        "/sino-health/dietRecordForHealth/get-view-diet",
        "/sino-health/sportRecordForHealth/get-view-sport",
        "/sino-health/detectionDataForHealth/get-view-health-other",
        "/sino-health/detectionDataForHealth/get-view-health-glucose",
        "/sino-assess/v1/scheme-answer/get-view-food-scheme",
        "/sino-user/v1/query-user/get-drug-front-view",
        "/sino-portrait/v1/tag/get-tree",
        "/sino-order/v1/service-pack-order/get-unfinish-pack-order-list",
        "/sino-order/v1/service-pack-order/view-list",
    ]:
        respx.get(f"{base}{path}").respond(200, json=ok)
    respx.post(f"{base}/sino-work/v1/followup-log/page").respond(200, json=ok)

    full = await client.get_user_full("uid-1")
    assert full["info"] == {"hello": 1}
    assert full["view"] is None
    assert "view" in full["_errors"]
