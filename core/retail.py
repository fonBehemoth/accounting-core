"""Розница: метод «по цене продажи» — заполнение переоценки и отчёт по наценке.

Сам расчёт наценки — в register.recalc_retail; проведение — в documents (_retail_movement).
"""
from datetime import date, timedelta

from . import prices, register
from .errors import DocumentError


def revaluation_lines(conn, organization_id: int, warehouse_id: int, on: date) -> list[dict]:
    """Строки переоценки по изменению цен: товары с остатком на начало дня `on`,
    у которых цена продажи склада на `on` отличается от цены на предыдущий день.

    Цены — с НДС, если организация плательщик НДС (как товар учитывается в рознице).
    """
    org = conn.execute("SELECT name, vat_payer, cost_method FROM catalog_organization WHERE id = %s",
                       (organization_id,)).fetchone()
    if org is None:
        raise DocumentError(f"Организация {organization_id} не найдена")
    if org["cost_method"] != "retail":
        raise DocumentError(f"Переоценка нужна только организациям с методом «По цене продажи»; "
                            f"у «{org['name']}» другой метод себестоимости")
    with_vat = True if org["vat_payer"] else None
    result = []
    for row in register.balances(conn, on, register.START_OF_DAY, warehouse_id=warehouse_id,
                                 organization_id=organization_id):
        if row["balance"] <= 0:
            continue
        new = prices.sale_price(conn, warehouse_id, row["product_id"], on, with_vat)
        old = prices.sale_price(conn, warehouse_id, row["product_id"], on - timedelta(days=1), with_vat)
        if new is None or old is None or new["price"] == old["price"]:
            continue
        result.append({"product_id": row["product_id"], "quantity": row["balance"],
                       "old_price": old["price"], "price": new["price"]})
    return result
