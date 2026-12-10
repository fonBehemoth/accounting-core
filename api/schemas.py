from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CatalogItemIn(BaseModel):
    code: str
    name: str


class CatalogItem(CatalogItemIn):
    id: int
    deletion_mark: bool


class OrganizationIn(BaseModel):
    name: str
    prefix: str | None = None  # пусто — программа подберёт по названию


class Organization(BaseModel):
    id: int
    name: str
    prefix: str
    has_documents: bool  # есть документы — префикс менять нельзя
    deletion_mark: bool


class CounterpartyIn(BaseModel):
    name: str
    country: str | None = None  # страна регистрации (UA, PL, DE...); пусто — страна установки
    code: str | None = None  # Украина: ЄДРПОУ / РНОКПП; иностранец: налоговый номер; обязателен
    confirm_duplicate: bool = False  # пользователь подтвердил: это не дубль


class Counterparty(BaseModel):
    id: int
    name: str
    country: str
    code: str
    deletion_mark: bool


class Country(BaseModel):
    code: str
    name: str


class CurrencyIn(BaseModel):
    code: str  # ISO 4217: EUR, USD
    name: str | None = None  # для известных кодов подставляется само
    decimals: int | None = None


class CurrencyUpdate(BaseModel):
    name: str


class Currency(BaseModel):
    id: int
    code: str
    name: str
    decimals: int
    is_base: bool  # основная валюта учёта (задаётся страной установки)
    deletion_mark: bool
    last_rate_date: date | None
    last_rate: Decimal | None
    last_multiplicity: int | None


class RateIn(BaseModel):
    rate_date: date
    rate: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    multiplicity: int = Field(default=1, gt=0)


class Rate(RateIn):
    pass


class PrefixSuggestion(BaseModel):
    prefix: str


class LineIn(BaseModel):
    product_id: int
    quantity: Decimal = Field(gt=0, max_digits=15, decimal_places=3)


class DocumentIn(BaseModel):
    doc_type: Literal["purchase", "sale", "receipt", "issue"]
    organization_id: int | None = None  # можно не указывать, если организация одна
    counterparty_id: int | None = None  # поставщик / покупатель
    doc_date: datetime
    warehouse_id: int
    lines: list[LineIn]
    post: bool = False


class DocumentUpdate(BaseModel):
    counterparty_id: int | None = None  # передан null — очистить; не передан — не менять
    doc_date: datetime | None = None
    warehouse_id: int | None = None
    lines: list[LineIn] | None = None


class Line(BaseModel):
    line_no: int
    product_id: int
    product: str
    quantity: Decimal


class Document(BaseModel):
    id: int
    doc_type: str
    number: str
    doc_date: datetime
    doc_day: date
    day_order: int
    organization_id: int
    organization: str
    counterparty_id: int | None
    counterparty: str | None
    warehouse_id: int
    warehouse: str
    posted: bool
    deletion_mark: bool
    lines: list[Line]


class DocumentListItem(BaseModel):
    id: int
    doc_type: str
    number: str
    doc_date: datetime
    doc_day: date
    day_order: int
    organization_id: int
    organization: str
    counterparty_id: int | None
    counterparty: str | None
    warehouse_id: int
    warehouse: str
    posted: bool
    deletion_mark: bool
    quantity: Decimal | None


class MarkIn(BaseModel):
    mark: bool  # true — пометить на удаление, false — снять пометку


class MarkedObject(BaseModel):
    kind: Literal["document", "organization", "counterparty", "warehouse", "product", "currency"]
    id: int
    title: str  # вид объекта: «Документ», «Товар»...
    name: str


class KeptObject(MarkedObject):
    reason: str  # почему не удалён


class DeletionResult(BaseModel):
    deleted: list[MarkedObject]
    kept: list[KeptObject]


class MoveIn(BaseModel):
    position: int = Field(ge=1)


class BalanceRow(BaseModel):
    organization_id: int
    organization: str
    warehouse_id: int
    warehouse: str
    product_id: int
    product: str
    balance: Decimal


class TurnoverRow(BaseModel):
    organization_id: int
    organization: str
    warehouse_id: int
    warehouse: str
    product_id: int
    product: str
    opening: Decimal
    receipt: Decimal
    expense: Decimal
    closing: Decimal
