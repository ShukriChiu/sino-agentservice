import json
from pathlib import Path

import pytest
import respx
from httpx import Response

from app.auth.token_provider import SinoTokenProvider
from app.config import Settings


@pytest.fixture
def oauth_settings(tmp_path: Path) -> Settings:
    return Settings(
        ican_base_url="https://ican.test",
        ican_token="",
        ican_token_cache_path=str(tmp_path / "tok.json"),
        sino_client_id="test-id",
        sino_client_secret="test-secret",
        ican_username="demo.user",
        ican_password="secret-pass",
    )


@respx.mock
async def test_password_login_writes_cache(oauth_settings: Settings, tmp_path: Path):
    respx.post("https://ican.test/api/sino-auth/oauth/token").mock(
        return_value=Response(
            200,
            json={
                "access_token": "acc1",
                "refresh_token": "ref1",
                "expires_in": 7200,
                "real_name": "Demo",
            },
        )
    )
    p = SinoTokenProvider(oauth_settings)
    await p.warmup()
    tok = await p.get_token()
    assert tok == "acc1"
    cache_file = tmp_path / "tok.json"
    assert cache_file.exists()
    data = json.loads(cache_file.read_text())
    assert data["access_token"] == "acc1"
    assert data["refresh_token"] == "ref1"
    assert "demo.user@sinocare.com" in data["username"]


@respx.mock
async def test_refresh_before_margin(oauth_settings: Settings, tmp_path: Path):
    cache_path = tmp_path / "tok.json"
    cache_path.write_text(
        json.dumps(
            {
                "access_token": "old",
                "refresh_token": "ref1",
                "expires_at": "2099-01-01T00:00:00+00:00",
                "username": "a@sinocare.com",
            }
        ),
        encoding="utf-8",
    )
    # margin 3600s — exp 2099 is not within margin, should keep old token
    p = SinoTokenProvider(oauth_settings)
    await p.warmup()
    assert await p.get_token() == "old"
