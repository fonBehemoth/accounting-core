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


class ProductIn(CatalogItemIn):
    vat_rate_id: int | None = None  # ставка НДС по умолчанию; пусто — общая ставка по умолчанию


class Product(CatalogItem):
    vat_rate_id: int | None


class WarehouseIn(CatalogItemIn):
    price_kind_id: int | None = None  # по каким ценам продаёт склад; пусто — вид цен по умолчанию


class Warehouse(CatalogItem):
    price_kind_id: int | None


class PriceKindIn(BaseModel):
    name: str
    includes_vat: bool = True


class PriceKind(PriceKindIn):
    id: int
    is_default: bool
    deletion_mark: bool


class PriceIn(BaseModel):
    price_kind_id: int
    product_id: int
    price_date: date
    price: Decimal = Field(ge=0, max_digits=18, decimal_places=4)


class PriceRow(BaseModel):
    product_id: int
    code: str
    product: str
    price_date: date
    price: Decimal


class PriceHistoryRow(BaseModel):
    price_date: date
    price: Decimal


class SalePrice(BaseModel):
    price: Decimal
    includes_vat: bool
    price_kind_id: int
    price_kind: str


class OrganizationIn(BaseModel):
    name: str
    prefix: str | None = None  # пусто — программа подберёт по названию
    vat_payer: bool | None = None  # не передано — не менять (новая — плательщик)
    cost_method: Literal["average", "fifo", "retail"] | None = None  # не передано — не менять (новая — средняя)


class Organization(BaseModel):
    id: int
    name: str
    prefix: str
    has_documents: bool  # есть документы — префикс менять нельзя
    vat_payer: bool
    cost_method: str  # average — средневзвешенная, fifo — ФИФО, retail — по цене продажи
    deletion_mark: bool
    closed_until: date | None = None  # дата запрета изменения


class ClosedUntilIn(BaseModel):
    closed_until: date | None  # None — снять запрет


class CounterpartyIn(BaseModel):
    name: str
    country: str | None = None  # страна регистрации (UA, PL, DE...); пусто — страна установки
    code: str | None = None  # Украина: ЄДРПОУ / РНОКПП; иностранец: налоговый номер; обязателен
    confirm_duplicate: bool = False  # пользователь подтвердил: это не дубль
    prices_include_vat: bool | None = None  # не передано — не менять (новый — цены без НДС)


class Counterparty(BaseModel):
    id: int
    name: str
    country: str
    code: str
    prices_include_vat: bool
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


class VatRateIn(BaseModel):
    name: str
    kind: Literal["rate", "exempt", "not_payer"] = "rate"
    percent: Decimal | None = None
    active_from: date | None = None
    active_to: date | None = None


class VatRateUpdate(BaseModel):
    name: str
    active_from: date | None = None
    active_to: date | None = None


class VatRate(VatRateIn):
    id: int
    is_default: bool
    deletion_mark: bool


class LineIn(BaseModel):
    product_id: int
    quantity: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    price: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)  # в списании — пусто
    vat_rate_id: int | None = None  # пусто — ставка товара или по умолчанию
    old_price: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)  # только в переоценке


class DocumentIn(BaseModel):
    doc_type: Literal["purchase", "sale", "receipt", "issue", "revaluation"]
    organization_id: int | None = None  # можно не указывать, если организация одна
    counterparty_id: int | None = None  # поставщик / покупатель
    doc_date: datetime
    warehouse_id: int
    lines: list[LineIn]
    post: bool = False
    currency_id: int | None = None  # пусто — основная валюта
    prices_include_vat: bool | None = None  # пусто — как у контрагента
    supplier_doc_number: str | None = None  # только поступление: номер документа поставщика
    supplier_doc_date: date | None = None
    confirm_duplicate: bool = False  # пользователь подтвердил: документ поставщика вводится не повторно


class DocumentUpdate(BaseModel):
    counterparty_id: int | None = None  # передан null — очистить; не передан — не менять
    doc_date: datetime | None = None
    warehouse_id: int | None = None
    lines: list[LineIn] | None = None
    currency_id: int | None = None  # не передано — не менять
    prices_include_vat: bool | None = None  # не передано — не менять
    supplier_doc_number: str | None = None  # не передано — не менять
    supplier_doc_date: date | None = None
    confirm_duplicate: bool = False


class Line(BaseModel):
    line_no: int
    product_id: int
    product: str
    quantity: Decimal
    price: Decimal | None
    old_price: Decimal | None = None  # переоценка: старая цена
    vat_rate_id: int | None
    vat_rate: str | None
    amount: Decimal | None
    vat_amount: Decimal | None
    net_amount: Decimal | None
    net_base: Decimal | None  # без НДС, в основной валюте
    vat_base: Decimal | None  # НДС в основной валюте
    cost: Decimal | None  # себестоимость по регистру (у проведённого): приход — из документа, расход — по методу
    # Метод «по цене продажи» (у проведённого): продажная стоимость, НДС и наценка в ней.
    retail_value: Decimal | None = None
    retail_vat: Decimal | None = None
    retail_margin: Decimal | None = None
    loss: Decimal | None = None  # переоценка: уценка ниже себестоимости — потеря от обесценения


class Document(BaseModel):
    id: int | None  # пусто — расчёт без записи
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
    currency_id: int
    currency: str
    currency_rate: Decimal
    currency_multiplicity: int
    prices_include_vat: bool
    amount: Decimal | None
    vat_amount: Decimal | None
    previous_number: str | None = None  # номер до переноса в другой год
    supplier_doc_number: str | None = None
    supplier_doc_date: date | None = None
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
    amount: Decimal | None
    vat_amount: Decimal | None
    currency: str


class MarkIn(BaseModel):
    mark: bool  # true — пометить на удаление, false — снять пометку


class MarkedObject(BaseModel):
    kind: Literal["document", "organization", "counterparty", "warehouse", "product", "currency", "vat_rate", "price_kind"]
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
    amount: Decimal | None  # пусто без права видеть себестоимость; стоимость остатка в основной валюте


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
    opening_amount: Decimal | None  # пусто без права видеть себестоимость
    receipt_amount: Decimal | None  # пусто без права видеть себестоимость
    expense_amount: Decimal | None  # пусто без права видеть себестоимость
    closing_amount: Decimal | None  # пусто без права видеть себестоимость


class RevaluationLine(BaseModel):
    product_id: int
    product: str
    quantity: Decimal
    old_price: Decimal
    price: Decimal


class RetailRow(BaseModel):
    organization_id: int
    organization: str
    warehouse_id: int
    warehouse: str
    product_id: int
    product: str
    retail: Decimal  # продажная стоимость остатка (с НДС)
    vat: Decimal     # НДС в ней
    margin: Decimal  # торговая наценка
    cost: Decimal    # себестоимость = продажная − НДС − наценка


# ---------- Пользователи и вход ----------

class User(BaseModel):
    id: int
    login: str
    full_name: str
    blocked: bool
    must_change_password: bool
    has_password: bool
    last_login: datetime | None = None
    roles: list[int]
    overrides: dict[str, bool]  # личные исключения: право -> разрешить (true) / запретить (false)
    organizations: list[int]  # доступные организации; пусто — все
    warehouses: list[int]  # доступные склады; пусто — все
    is_owner: bool = False  # владелец: подтверждает опасные действия администратора
    valid_until: date | None = None  # временный доступ: после этой даты войти нельзя
    auth_kind: str = "local"  # local — пароль программы, domain — пароль Windows (домен)
    notice: str | None = None  # пояснение к ответу (например, «ждёт подтверждения владельцем»)


class ViewingAs(BaseModel):
    id: int
    full_name: str


class CurrentUser(User):
    rights: list[str]  # итоговые права: роли + исключения
    viewing_as: ViewingAs | None = None  # «глазами пользователя»: чьими глазами смотрит (только просмотр)


class ViewAsIn(BaseModel):
    user_id: int | None = None  # None — закончить просмотр


class MatrixUser(BaseModel):
    id: int
    login: str
    full_name: str
    valid_until: date | None = None
    rights: list[str]
    organizations: list[int]
    warehouses: list[int]


class UserIn(BaseModel):
    login: str
    full_name: str
    password: str | None = None  # не нужен, если domain
    roles: list[int] = []
    domain: bool = False  # входит паролем Windows (домен)


class DomainSettings(BaseModel):
    url: str  # ldaps://dc.company.local
    upn_suffix: str  # company.local — логин входит как логин@company.local
    starttls: bool = False


class UserUpdate(BaseModel):
    full_name: str | None = None
    blocked: bool | None = None
    valid_until: date | None = None  # доступ до этой даты включительно; передать null — бессрочно


class UserAccess(BaseModel):
    roles: list[int] | None = None
    overrides: dict[str, bool] | None = None
    organizations: list[int] | None = None  # [] — все
    warehouses: list[int] | None = None  # [] — все


class Right(BaseModel):
    code: str
    name: str
    section: str
    action: str


class Role(BaseModel):
    id: int
    code: str | None
    name: str
    description: str
    rights: list[str]
    users: int
    builtin: bool
    changed: bool  # готовая роль изменена (есть «Вернуть как было»)


class RoleIn(BaseModel):
    name: str
    description: str = ""
    rights: list[str] = []


class RoleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    rights: list[str] | None = None


class PasswordReset(BaseModel):
    password: str


class LoginIn(BaseModel):
    login: str
    password: str


class SetupIn(BaseModel):
    login: str
    full_name: str
    password: str


class PasswordChange(BaseModel):
    old_password: str = ""
    new_password: str


class AuthState(BaseModel):
    setup_needed: bool
    dev_mode: bool
    user: CurrentUser | None
    pending_approvals: int = 0  # владельцу: сколько изменений ждут его подтверждения


class AuditEvent(BaseModel):
    id: int
    at: datetime
    user_id: int | None
    user_login: str | None
    client_addr: str | None
    event: str
    object_kind: str | None
    object_id: int | None
    object_name: str | None
    organization_id: int | None
    closed_period: bool
    details: dict
