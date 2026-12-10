from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.errors import ForeignKeyViolation
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from core import db
from core.catalogs import CatalogError
from core.counterparties import CounterpartyError, PossibleDuplicateError
from core.currencies import CurrencyError
from core.vat import VatError
from core.prices import PriceError
from core.deletion import DeletionError
from core.organizations import OrganizationError
from core.errors import AccountingError, DocumentError, DuplicateDocumentError, NegativeBalanceError

from .routes import catalogs, counterparties, currencies, deletion, prices, vat, documents, organizations, stock

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def create_app(dsn: str | None = None, serve_ui: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = ConnectionPool(dsn or db.dsn(), min_size=1, max_size=10, open=True,
                              kwargs={"row_factory": dict_row, "autocommit": True})
        with pool.connection() as conn:
            db.init_schema(conn)
        app.state.pool = pool
        yield
        pool.close()

    app = FastAPI(title="Система учёта — API", lifespan=lifespan)

    @app.exception_handler(NegativeBalanceError)
    async def negative(_: Request, exc: NegativeBalanceError):
        return JSONResponse(status_code=409, content={
            "error": "negative_balance", "message": str(exc),
            "shortages": [
                {**s, "period": s["period"].isoformat(), "balance": str(s["balance"])}
                for s in exc.shortages
            ],
        })

    @app.exception_handler(PossibleDuplicateError)
    async def possible_duplicate(_: Request, exc: PossibleDuplicateError):
        # 409: не ошибка данных, а вопрос пользователю. Повторить с confirm_duplicate=true.
        return JSONResponse(status_code=409, content={
            "error": "possible_duplicate", "message": str(exc), "matches": exc.matches})

    @app.exception_handler(DuplicateDocumentError)
    async def duplicate_document(_: Request, exc: DuplicateDocumentError):
        # Как и у контрагентов: вопрос пользователю, повторить с confirm_duplicate=true.
        return JSONResponse(status_code=409, content={
            "error": "possible_duplicate", "message": str(exc),
            "matches": [{"id": m["id"], "number": m["number"]} for m in exc.matches]})

    @app.exception_handler(AccountingError)
    async def accounting(_: Request, exc: AccountingError):
        code = 404 if "не найден" in str(exc) else 400
        kind = "document" if isinstance(exc, DocumentError) else \
               "catalog" if isinstance(exc, (CatalogError, OrganizationError, CounterpartyError, DeletionError, CurrencyError, VatError, PriceError)) else "accounting"
        return JSONResponse(status_code=code, content={"error": kind, "message": str(exc)})

    @app.exception_handler(ForeignKeyViolation)
    async def bad_reference(_: Request, exc: ForeignKeyViolation):
        return JSONResponse(status_code=400, content={
            "error": "reference", "message": "Указан несуществующий склад, товар, организация или контрагент"})

    app.include_router(catalogs.router, prefix="/api")
    app.include_router(organizations.router, prefix="/api")
    app.include_router(counterparties.router, prefix="/api")
    app.include_router(documents.router, prefix="/api")
    app.include_router(stock.router, prefix="/api")
    app.include_router(currencies.router, prefix="/api")
    app.include_router(vat.router, prefix="/api")
    app.include_router(prices.router, prefix="/api")
    app.include_router(deletion.router, prefix="/api")

    if serve_ui and UI_DIR.exists():
        app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
    return app
