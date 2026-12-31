import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, Response, status
from pydantic import BaseModel
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy.exc import SQLAlchemyError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from alphapulse.auth_api import require_csrf_header, require_portfolio_unlock, require_session
from alphapulse.auth_api import router as auth_router
from alphapulse.backtest_api import router as backtest_router
from alphapulse.candidates_api import router as candidates_router
from alphapulse.cas.statement import CHILD as CAS_CHILD
from alphapulse.cas_api import router as cas_router
from alphapulse.clock import Clock, utc_now
from alphapulse.connections_api import router as connections_router
from alphapulse.corporate_actions_api import router as corporate_actions_router
from alphapulse.db import check_database, create_db_engine
from alphapulse.documents_api import router as documents_router
from alphapulse.dossier_api import router as dossier_router
from alphapulse.exit_loads_api import router as exit_loads_router
from alphapulse.extraction_api import router as extraction_router
from alphapulse.feed_api import router as feed_router
from alphapulse.fund_api import router as fund_router
from alphapulse.fund_explorer_api import router as fund_explorer_router
from alphapulse.funds_backtest_api import router as funds_backtest_router
from alphapulse.holdings_api import router as holdings_router
from alphapulse.instruments_api import router as instruments_router
from alphapulse.journal_api import router as journal_router
from alphapulse.ledger_api import router as ledger_router
from alphapulse.live_api import Relay
from alphapulse.live_api import router as live_router
from alphapulse.macro_api import router as macro_router
from alphapulse.market_api import router as market_router
from alphapulse.mutual_funds_api import advice_router as mutual_funds_advice_router
from alphapulse.mutual_funds_api import router as mutual_funds_router
from alphapulse.news_api import router as news_router
from alphapulse.overview_api import router as overview_router
from alphapulse.picks_api import router as picks_router
from alphapulse.picks_api import today_router as picks_today_router
from alphapulse.positions_api import router as positions_router
from alphapulse.proposal_api import router as proposal_router
from alphapulse.raw_store import RawStore
from alphapulse.reports_api import router as reports_router
from alphapulse.rules_api import router as rules_router
from alphapulse.screen_api import router as screen_router
from alphapulse.sectors_api import router as sectors_router
from alphapulse.settings import Settings
from alphapulse.suggestions_api import router as suggestions_router
from alphapulse.system_api import records_router
from alphapulse.system_api import router as system_router
from alphapulse.tax_api import profile_router as tax_profile_router
from alphapulse.tax_api import router as tax_router
from alphapulse.tax_desk_api import router as tax_desk_router
from alphapulse.themes_api import router as themes_router
from alphapulse.today_api import router as today_router
from alphapulse.trades_api import router as trades_router
from alphapulse.trendcalm_api import advice_router as trendcalm_advice_router
from alphapulse.trendcalm_api import router as trendcalm_router
from alphapulse.universe_api import router as universe_router
from alphapulse.valuation_api import router as valuation_router
from alphapulse.watchlist_api import router as watchlist_router

log = logging.getLogger(__name__)

# Every router is in exactly one of these two groups. tests/test_auth_api.py walks the routes
# to keep it so, and names each portfolio route.

# A login is enough. None of these returns Kushagra's book: his holdings, their quantities and
# values, his trades, gains and tax, or what to do about a holding. A route here that could
# name a holding takes `BookVisible` and leaves it out while the portfolio is locked.
OPEN_ROUTERS = (
    system_router,
    fund_router,
    fund_explorer_router,
    funds_backtest_router,
    macro_router,
    universe_router,
    documents_router,
    themes_router,
    extraction_router,
    sectors_router,
    backtest_router,
    screen_router,
    candidates_router,
    proposal_router,
    reports_router,
    dossier_router,
    journal_router,
    tax_router,
    watchlist_router,
    feed_router,
    live_router,
    instruments_router,
    news_router,
    market_router,
    valuation_router,
    corporate_actions_router,
    picks_router,
    trendcalm_router,
    mutual_funds_router,
)
# His book. Once a portfolio lock is set these also need this browser's unlock.
PORTFOLIO_ROUTERS = (
    holdings_router,
    ledger_router,
    trades_router,
    cas_router,
    tax_desk_router,
    tax_profile_router,
    exit_loads_router,
    picks_today_router,
    rules_router,
    suggestions_router,
    connections_router,
    records_router,
    trendcalm_advice_router,
    overview_router,
    mutual_funds_advice_router,
    today_router,
    positions_router,
)


TRUSTED_PROXIES = ["127.0.0.1", "::1"]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "error"]


def create_app(settings: Settings, clock: Clock = utc_now, relay: Relay | None = None) -> FastAPI:
    engine = create_db_engine(settings)
    redis = Redis.from_url(settings.redis_url, socket_timeout=2, socket_connect_timeout=2)
    # No socket timeout: a live stream waits on its subscription for as long as the feed is quiet.
    live_redis = AsyncRedis.from_url(settings.redis_url, socket_connect_timeout=2)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()
        redis.close()
        await live_redis.aclose()

    app = FastAPI(
        title="AlphaPulse", lifespan=lifespan, dependencies=[Depends(require_csrf_header)]
    )
    # The login throttle counts failures by client address, so only the local proxies (vite
    # preview, under Caddy or tailscale serve) may name it. From any other peer
    # X-Forwarded-For is ignored, and from a local one its rightmost non-local entry wins, the
    # address the outermost proxy saw rather than one the client wrote.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=TRUSTED_PROXIES)

    @app.get("/healthz")
    def healthz(response: Response) -> Health:
        try:
            check_database(engine)
        except SQLAlchemyError:
            log.warning("database check failed", exc_info=True)
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return Health(status="degraded", database="error")
        return Health(status="ok", database="ok")

    app.state.engine = engine
    app.state.redis = redis
    app.state.live_redis = live_redis
    app.state.relay = relay or Relay()
    app.state.live_streams = 0
    app.state.clock = clock
    app.state.auth_cookie_secure = settings.auth_cookie_secure
    app.state.raw_store = RawStore(settings.raw_data_dir)
    # Where a PDF and its page text pass between the API and its PDFium child, as anonymous
    # files. On the raw data volume because the API can always write there.
    app.state.pdf_scratch = settings.raw_data_dir / "scratch"
    # The command that reads a CAS. Tests replace it with a child that answers a fixture.
    app.state.cas_child = CAS_CHILD
    app.include_router(auth_router)
    for router in OPEN_ROUTERS:
        app.include_router(router, dependencies=[Depends(require_session)])
    for router in PORTFOLIO_ROUTERS:
        app.include_router(
            router, dependencies=[Depends(require_session), Depends(require_portfolio_unlock)]
        )
    return app


def run(settings: Settings) -> None:
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,
        # create_app applies the same middleware with a fixed list, which FORWARDED_ALLOW_IPS
        # must not widen.
        proxy_headers=False,
        # An open live stream would otherwise hold a restart until systemd's stop timeout.
        timeout_graceful_shutdown=5,
    )
