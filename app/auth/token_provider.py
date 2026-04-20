"""
iCan OAuth2 token lifecycle (same contract as icancgm-cli `sino-core::scrm`).

- Password grant: POST /api/sino-auth/oauth/token + Basic(client_id:client_secret)
- Refresh: grant_type=refresh_token
- Cache: JSON on disk (0600) so the service survives restarts without re-entering password.

Static `ICAN_TOKEN` (browser cookie JWT) is supported as fallback but cannot be
refreshed without OAuth credentials.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings

log = logging.getLogger(__name__)

AUTH_PATH = "/api/sino-auth/oauth/token"


def build_basic_auth_header(settings: Settings) -> str:
    if settings.sino_client_basic:
        return settings.sino_client_basic.strip()
    cid = settings.sino_client_id
    secret = settings.sino_client_secret
    if not cid or not secret:
        raise ValueError(
            "OAuth requires SINO_CLIENT_BASIC or SINO_CLIENT_ID + SINO_CLIENT_SECRET"
        )
    raw = f"{cid}:{secret}".encode()
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _jwt_exp_utc(token: str) -> datetime | None:
    """Decode JWT `exp` without verifying signature (read-only)."""
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload_b64 = parts[1]
    pad = "=" * (-len(payload_b64) % 4)
    try:
        payload = json.loads(
            base64.urlsafe_b64decode(payload_b64 + pad).decode("utf-8")
        )
    except (ValueError, json.JSONDecodeError):
        return None
    exp = payload.get("exp")
    if exp is None:
        return None
    return datetime.fromtimestamp(int(exp), tz=timezone.utc)


def _normalize_username(username: str) -> str:
    u = username.strip()
    if "@" not in u:
        u = f"{u}@sinocare.com"
    return u


@dataclass
class TokenCache:
    access_token: str
    refresh_token: str
    expires_at: str  # ISO 8601 UTC
    username: str
    real_name: str | None = None

    @property
    def expires_dt(self) -> datetime:
        return datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))

    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.expires_dt

    def expires_within(self, margin: timedelta) -> bool:
        return datetime.now(timezone.utc) + margin >= self.expires_dt


class SinoTokenProvider:
    """Thread-safe async token holder with proactive refresh window."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = asyncio.Lock()
        self._cache: TokenCache | None = None
        self._static_exp: datetime | None = None
        self._mode: str = "unset"  # oauth | static | cache_only

    def _cache_path(self) -> Path:
        p = self.settings.ican_token_cache_path
        if p:
            return Path(p).expanduser()
        return Path.home() / ".config" / "sino" / "agentservice_token.json"

    def _load_disk(self) -> TokenCache | None:
        path = self._cache_path()
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return TokenCache(
                access_token=data["access_token"],
                refresh_token=data["refresh_token"],
                expires_at=data["expires_at"],
                username=data["username"],
                real_name=data.get("real_name"),
            )
        except (KeyError, json.JSONDecodeError, OSError) as e:
            log.warning("Could not load token cache %s: %s", path, e)
            return None

    def _save_disk(self, cache: TokenCache) -> None:
        path = self._cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(asdict(cache), indent=2, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _oauth_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.settings.ican_base_url,
            timeout=self.settings.request_timeout_s,
        )

    async def _post_oauth(self, params: dict[str, str]) -> dict[str, Any]:
        auth = build_basic_auth_header(self.settings)
        async with self._oauth_client() as http:
            r = await http.post(
                AUTH_PATH,
                headers={"Authorization": auth},
                params=params,
            )
        if r.status_code >= 400:
            try:
                err = r.json()
                msg = (
                    err.get("error_description")
                    or err.get("msg")
                    or err.get("error")
                    or r.text
                )
            except json.JSONDecodeError:
                msg = r.text
            raise RuntimeError(f"OAuth HTTP {r.status_code}: {msg}")
        return r.json()

    @staticmethod
    def _parse_oauth_response(body: dict[str, Any]) -> tuple[str, str, datetime]:
        """Returns access_token, refresh_token, expires_at."""
        data: dict[str, Any] = body
        if isinstance(body.get("data"), dict):
            inner = body["data"]
            if inner.get("access_token"):
                data = inner
        access = data.get("access_token")
        refresh = data.get("refresh_token")
        exp_in = data.get("expires_in")
        if not access or not refresh or exp_in is None:
            raise RuntimeError(
                f"Unexpected OAuth response keys: {list(body.keys())} data_keys="
                f"{list(body.get('data', {})) if isinstance(body.get('data'), dict) else ''}"
            )
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(exp_in))
        return str(access), str(refresh), expires_at

    async def _login_password(self) -> TokenCache:
        user = _normalize_username(self.settings.ican_username)
        pwd_b64 = base64.b64encode(self.settings.ican_password.encode()).decode("ascii")
        body = await self._post_oauth(
            {
                "tenant_id": "000000",
                "scope": "all",
                "type": "account",
                "grant_type": "password",
                "username": user,
                "password": pwd_b64,
            }
        )
        access, refresh, exp = self._parse_oauth_response(body)
        real_name = None
        if isinstance(body.get("real_name"), str):
            real_name = body["real_name"]
        elif isinstance(body.get("data"), dict):
            real_name = body["data"].get("real_name")
        cache = TokenCache(
            access_token=access,
            refresh_token=refresh,
            expires_at=exp.isoformat(),
            username=user,
            real_name=real_name,
        )
        self._save_disk(cache)
        log.info("OAuth password login OK; expires_at=%s user=%s", cache.expires_at, user)
        return cache

    async def _login_refresh(self, refresh_token: str, username: str) -> TokenCache:
        body = await self._post_oauth(
            {
                "tenant_id": "000000",
                "scope": "all",
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }
        )
        access, refresh, exp = self._parse_oauth_response(body)
        cache = TokenCache(
            access_token=access,
            refresh_token=refresh,
            expires_at=exp.isoformat(),
            username=username,
            real_name=None,
        )
        self._save_disk(cache)
        log.info("OAuth refresh OK; expires_at=%s", cache.expires_at)
        return cache

    def _oauth_configured(self) -> bool:
        has_basic = bool(self.settings.sino_client_basic) or (
            bool(self.settings.sino_client_id) and bool(self.settings.sino_client_secret)
        )
        has_creds = bool(self.settings.ican_username) and bool(
            self.settings.ican_password
        )
        return has_basic and has_creds

    async def warmup(self) -> None:
        """Run at startup: load cache, refresh if inside margin."""
        async with self._lock:
            await self._ensure_fresh_unlocked()

    async def proactive_tick(self) -> None:
        """Background loop: refresh ~1h before expiry even if idle."""
        async with self._lock:
            await self._ensure_fresh_unlocked()

    async def get_token(self) -> str:
        async with self._lock:
            await self._ensure_fresh_unlocked()
            if self._cache:
                return self._cache.access_token
            if self.settings.ican_token:
                return self.settings.ican_token
            raise RuntimeError("No token available; configure OAuth or ICAN_TOKEN")

    async def _ensure_fresh_unlocked(self) -> None:
        margin = timedelta(seconds=self.settings.ican_refresh_margin_seconds)

        # 1) OAuth + password: prefer disk cache, then login
        if self._oauth_configured():
            self._mode = "oauth"
            if self._cache is None:
                self._cache = self._load_disk()
            if self._cache and not self._cache.is_expired():
                if self._cache.expires_within(margin):
                    try:
                        self._cache = await self._login_refresh(
                            self._cache.refresh_token, self._cache.username
                        )
                    except Exception as e:
                        log.warning("Refresh failed, trying password login: %s", e)
                        self._cache = await self._login_password()
                return
            if self._cache and self._cache.is_expired():
                try:
                    self._cache = await self._login_refresh(
                        self._cache.refresh_token, self._cache.username
                    )
                    return
                except Exception as e:
                    log.warning("Refresh failed on expired cache: %s", e)
            self._cache = await self._login_password()
            return

        # 2) OAuth client + refresh_token cache only (no password in env)
        has_basic = bool(self.settings.sino_client_basic) or (
            bool(self.settings.sino_client_id) and bool(self.settings.sino_client_secret)
        )
        if not self._oauth_configured() and has_basic:
            if self._cache is None:
                self._cache = self._load_disk()
            if self._cache:
                self._mode = "cache_only"
                if self._cache.is_expired() or self._cache.expires_within(margin):
                    self._cache = await self._login_refresh(
                        self._cache.refresh_token, self._cache.username
                    )
                return

        # 3) Static JWT from env
        if self.settings.ican_token:
            self._mode = "static"
            self._static_exp = _jwt_exp_utc(self.settings.ican_token)
            if self._static_exp and datetime.now(timezone.utc) + margin >= self._static_exp:
                log.error(
                    "ICAN_TOKEN expires soon or expired (%s); set OAuth creds for auto-refresh",
                    self._static_exp.isoformat(),
                )
            return

        raise RuntimeError(
            "No auth: set SINO_CLIENT_ID+SECRET + ICAN_USERNAME+ICAN_PASSWORD, "
            "or ICAN_TOKEN"
        )

    def status(self) -> dict[str, Any]:
        """Safe summary for /meta/auth (no secrets)."""
        exp: str | None = None
        if self._cache:
            exp = self._cache.expires_at
        elif self._static_exp:
            exp = self._static_exp.isoformat()
        return {
            "mode": self._mode,
            "expires_at": exp,
            "username": self._cache.username if self._cache else None,
            "cache_path": str(self._cache_path()),
        }


_provider: SinoTokenProvider | None = None


def init_token_provider(settings: Settings) -> SinoTokenProvider:
    global _provider
    _provider = SinoTokenProvider(settings)
    return _provider


def get_token_provider() -> SinoTokenProvider:
    if _provider is None:
        raise RuntimeError("Token provider not initialized (app lifespan)")
    return _provider
