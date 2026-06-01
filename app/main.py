import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .auth.token_provider import init_token_provider
from .config import get_settings
from .routers import behavior, cgm, clinical, meta, notify, staff, users

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    provider = init_token_provider(settings)
    await provider.warmup()
    log.info(
        "sino-agentservice up; iCan=%s auth=%s",
        settings.ican_base_url,
        provider.status(),
    )

    async def token_refresh_loop() -> None:
        while True:
            await asyncio.sleep(max(30, settings.ican_token_refresh_loop_seconds))
            try:
                await provider.proactive_tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("background token refresh failed")

    refresh_task = asyncio.create_task(token_refresh_loop())
    try:
        yield
    finally:
        refresh_task.cancel()
        try:
            await refresh_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="sino-agentservice",
    description=(
        "Async wrapper around iCan SCRM (https://ican.sinocare.com) for internal "
        "dashboards and AI agents. Prefer OAuth2 password + refresh_token "
        "(`SINO_CLIENT_*` + `ICAN_USERNAME` / `ICAN_PASSWORD`); static `ICAN_TOKEN` "
        "is a dev fallback."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

settings = get_settings()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip() for o in settings.cors_origins.split(",") if o.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(meta.router)
app.include_router(staff.router)
app.include_router(users.router)
app.include_router(cgm.router)
app.include_router(behavior.router)
app.include_router(behavior.write_router)
app.include_router(clinical.user_router)
app.include_router(clinical.order_router)
app.include_router(clinical.write_router)
app.include_router(notify.router)


@app.get("/healthz", tags=["meta"])
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
