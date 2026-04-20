# sino-agentservice

Async FastAPI wrapper around **iCan SCRM** (`https://ican.sinocare.com`) so internal AI agents can pull a user's full profile, health records, tags, orders, and follow-up logs through one stable HTTP surface.

- **Stack**: Python 3.14, FastAPI, httpx, pydantic-settings, uv
- **Auth model**: `sino-auth` JWT — **production** uses OAuth2 password + refresh (same contract as `icancgm-cli` / `sino auth login`). **Dev** can paste a browser `TOKEN` cookie into `ICAN_TOKEN` (no auto-refresh).
- **Read-only**: this service never writes to iCan

## Quick start

```bash
cd sino-agentservice
cp .env.example .env
# Production: set SINO_CLIENT_ID + SINO_CLIENT_SECRET + ICAN_USERNAME + ICAN_PASSWORD
# (same OAuth client as the internal `sino` CLI — ask platform for client_id/secret if missing)
# Dev only: paste TOKEN cookie into ICAN_TOKEN (URL-decode %3D -> =)

uv sync
uv run fastapi dev app/main.py
```

Open http://127.0.0.1:8000/docs.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/healthz` | liveness |
| GET | `/meta/auth` | token mode + `expires_at` (no secrets) |
| GET | `/staff/me` | current iCan token owner |
| GET | `/users/lookup?phone=...` | resolve plaintext phone → userId |
| GET | `/users/lookup?keyword=...` | fuzzy search (paged) |
| GET | `/users/{user_id}` | **aggregated** profile (parallel fan-out) |
| GET | `/users/by-phone/{phone}` | aggregated, lookup + fan-out in one call |
| GET | `/users/{user_id}/{info,view,glucose,diet,sport,health-other,drug,food-scheme,tags,orders,followup,qw-customer}` | individual fragments |
| GET | `/users/{user_id}/phone?source=...` | **audited phone unmask**, requires `source` |

## Aggregated payload shape

`GET /users/{user_id}` returns:

```json
{
  "user_id": "...",
  "_errors": { "<key>": "<exception summary>" },
  "info": {...}, "view": {...}, "qw_customer": [...],
  "diet": {...}, "sport": {...}, "health_other": {...}, "glucose": {...},
  "food_scheme": null, "drug": null, "marked_tags": [...],
  "open_orders": [...], "order_history": {...}, "followup_log": {...}
}
```

Fragments that fail upstream become `null` and are listed in `_errors`, so a partial outage doesn't fail the whole call.

## Token auto-refresh (OAuth2)

iCan exposes the same OAuth2 endpoints the SPA and `icancgm-cli` use:

- `POST /api/sino-auth/oauth/token` with `Authorization: Basic …` and `grant_type=password` (password is **base64-encoded** in the query string, matching the Rust client).
- `grant_type=refresh_token` for rotation.

`sino-agentservice` stores `access_token`, `refresh_token`, and `expires_at` in a JSON file (default `~/.config/sino/agentservice_token.json`, mode `0600`). On startup and every `ICAN_TOKEN_REFRESH_LOOP_SECONDS` (default 120s), it refreshes **one hour** before expiry (`ICAN_REFRESH_MARGIN_SECONDS`, default 3600). Every API call also runs the same check under a lock, so concurrent requests do not stampede the token endpoint.

**You do not need headless Chrome** — password + refresh is enough for a 24/7 dashboard backend.

Fallback: if only `ICAN_TOKEN` is set, the service uses it until the JWT `exp` claim passes the margin window; logs an error asking you to configure OAuth (refresh is impossible without `refresh_token`).

## Sensitive data — read this

- `/users/{user_id}/phone` calls iCan's **audited** unmask endpoint. The server records *who* (the JWT subject) called it, *for whom*, and *why* (`sourceDescr`). Never call it without a meaningful `source`. Don't log the response.
- The fuzzy search backs onto a 17M-row table; always pair vague keywords with extra filters or a small `size`.
- `userId` may be a 24-char Mongo ObjectId (legacy users) **or** a 19-digit Snowflake (new users). Always treat as `str`.

## Tests

```bash
uv run pytest -q
```

Tests use `respx` to mock the iCan HTTP layer; no live calls.
