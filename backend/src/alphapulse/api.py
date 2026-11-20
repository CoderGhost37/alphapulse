import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from fastapi import FastAPI, Response, status
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from alphapulse.backtest_api import router as backtest_router
from alphapulse.candidates_api import router as candidates_router
from alphapulse.clock import Clock, utc_now
from alphapulse.db import check_database, create_db_engine
from alphapulse.documents_api import router as documents_router
from alphapulse.dossier_api import router as dossier_router
from alphapulse.extraction_api import router as extraction_router
from alphapulse.fund_api import router as fund_router
from alphapulse.macro_api import router as macro_router
from alphapulse.proposal_api import router as proposal_router
from alphapulse.raw_store import RawStore
from alphapulse.reports_api import router as reports_router
from alphapulse.screen_api import router as screen_router
from alphapulse.sectors_api import router as sectors_router
from alphapulse.settings import Settings
from alphapulse.system_api import router as system_router
from alphapulse.themes_api import router as themes_router
from alphapulse.universe_api import router as universe_router

log = logging.getLogger(__name__)


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "error"]


def create_app(settings: Settings, clock: Clock = utc_now) -> FastAPI:
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="AlphaPulse", lifespan=lifespan)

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
    app.state.clock = clock
    app.state.raw_store = RawStore(settings.raw_data_dir)
    # Where a PDF and its page text pass between the API and its PDFium child, as anonymous
    # files. On the raw data volume because the API can always write there.
    app.state.pdf_scratch = settings.raw_data_dir / "scratch"
    app.include_router(system_router)
    app.include_router(fund_router)
    app.include_router(macro_router)
    app.include_router(universe_router)
    app.include_router(documents_router)
    app.include_router(themes_router)
    app.include_router(extraction_router)
    app.include_router(sectors_router)
    app.include_router(backtest_router)
    app.include_router(screen_router)
    app.include_router(candidates_router)
    app.include_router(proposal_router)
    app.include_router(reports_router)
    app.include_router(dossier_router)
    return app


def run(settings: Settings) -> None:
    uvicorn.run(
        create_app(settings), host=settings.api_host, port=settings.api_port, log_config=None
    )
