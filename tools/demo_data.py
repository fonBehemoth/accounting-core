"""Демо-данные для показа экранов.

    python -m tools.demo_data

ВНИМАНИЕ: база ACCOUNTING_DSN очищается полностью. Не запускать на рабочей базе.
"""
from datetime import datetime

from core import catalogs, counterparties, currencies, db, organizations, prices, retail as retail_lines, vat
from core import documents as docs
from core.documents import ISSUE, PURCHASE, RECEIPT, REVALUATION, SALE, Line


def main():
    conn = db.connect()
    db.create_schema(conn)
    keller = organizations.create_organization(conn, "Keller Logistics LLC")   # КЛ
    dubois = organizations.create_organization(conn, "Dubois Trade SARL")      # ДТ
    organizations.set_cost_method(conn, dubois, "fifo")                        # для примера — ФИФО
    supplier = counterparties.create_counterparty(conn, "Clara Dubois Coffee Import", "14360570")
    customer = counterparties.create_counterparty(conn, "FOP Daniel Keller", "1759013776")
    main_wh = catalogs.create_warehouse(conn, "WH-01", "Main warehouse (Keller Logistics)")
    branch = catalogs.create_warehouse(conn, "WH-02", "Branch warehouse (Dubois Trade)")
    coffee = catalogs.create_product(conn, "P-001", "Coffee beans 1 kg")
    tea = catalogs.create_product(conn, "P-002", "Green tea 100 g")
    sugar = catalogs.create_product(conn, "P-003", "Cane sugar 500 g")
    eur = currencies.create_currency(conn, "EUR")
    usd = currencies.create_currency(conn, "USD")
    for day, e, u in ((1, "48.62", "41.95"), (4, "48.71", "42.03"), (8, "48.55", "41.88")):  # демо-курсы
        currencies.set_rate(conn, eur, datetime(2026, 12, day).date(), e)
        currencies.set_rate(conn, usd, datetime(2026, 12, day).date(), u)

    import_supplier = counterparties.create_counterparty(conn, "Keller Kaffee GmbH", "DE811234567", country="DE")
    counterparties.set_prices_include_vat(conn, customer, True)  # ФОП-покупателю цены называем с НДС
    catalogs.set_product_vat_rate(conn, tea, next(r["id"] for r in vat.list_rates(conn) if r["name"] == "7%"))

    retail = prices.create_kind(conn, "Розничная")                      # с НДС, по умолчанию
    wholesale = prices.create_kind(conn, "Оптовая", includes_vat=False)
    for product, r, w in ((coffee, 540, 420), (tea, "149.80", 120), (sugar, 72, 55)):
        prices.set_price(conn, retail, product, datetime(2026, 12, 1).date(), r)
        prices.set_price(conn, wholesale, product, datetime(2026, 12, 1).date(), w)
    prices.set_price(conn, retail, coffee, datetime(2026, 12, 8).date(), 560)

    def doc(kind, day, org, wh, lines, post=True, **kw):
        kw.setdefault("counterparty_id", {PURCHASE: supplier, SALE: customer}.get(kind))
        return docs.create_document(conn, kind, None, datetime(2026, 12, day, 10, 0), wh,
                                    [Line(*ln) for ln in lines], post=post, organization_id=org, **kw)

    doc(RECEIPT, 1, keller, main_wh, [(coffee, 100, 320), (tea, 50, 85), (sugar, 200, 42)])  # ввод остатков
    doc(RECEIPT, 1, dubois, branch, [(coffee, 20, 330)])
    doc(SALE, 3, keller, main_wh, [(coffee, 30, 540), (sugar, 20, 72)])
    doc(SALE, 5, keller, main_wh, [(tea, 10, "149.80")])
    no_vat = next(r["id"] for r in vat.list_rates(conn) if r["kind"] == "not_payer")
    # Импорт: в счёте иностранного поставщика украинского НДС нет (НДС платится на таможне).
    doc(PURCHASE, 5, keller, main_wh, [(coffee, 15, "7.20", no_vat)], currency_id=eur,
        counterparty_id=import_supplier)
    doc(ISSUE, 6, keller, main_wh, [(sugar, 2)])                                  # порча
    doc(SALE, 7, dubois, branch, [(coffee, 5, 560)], post=False)

    # Розница: метод «по цене продажи», магазин со своим видом цен.
    shop_org = organizations.create_organization(conn, "Clara Retail Shop", "КР")
    organizations.set_cost_method(conn, shop_org, "retail")
    shop = catalogs.create_warehouse(conn, "SH-01", "Shop (Clara Retail)")
    shop_kind = prices.create_kind(conn, "Магазин")
    prices.set_warehouse_kind(conn, shop, shop_kind)
    for product, r in ((coffee, 600), (tea, 160), (sugar, 80)):
        prices.set_price(conn, shop_kind, product, datetime(2026, 12, 1).date(), r)
    prices.set_price(conn, shop_kind, sugar, datetime(2026, 12, 9).date(), 70)      # уценка сахара
    drinks = catalogs.create_margin_group(conn, "Кофе и чай")                       # группы наценки
    grocery = catalogs.create_margin_group(conn, "Бакалея")
    for product, group in ((coffee, drinks), (tea, drinks), (sugar, grocery)):
        catalogs.set_product_margin_group(conn, product, group)
    doc(PURCHASE, 2, shop_org, shop, [(coffee, 10, 380), (tea, 20, 100), (sugar, 30, 50)])
    doc(SALE, 4, shop_org, shop, [(coffee, 3, 600), (tea, 5, 160)])
    reval = retail_lines.revaluation_lines(conn, shop_org, shop, datetime(2026, 12, 9).date())
    docs.create_document(conn, REVALUATION, None, datetime(2026, 12, 9, 8, 0), shop,
                         [Line(r["product_id"], r["quantity"], r["price"], old_price=r["old_price"]) for r in reval],
                         post=True, organization_id=shop_org)
    doc(SALE, 9, shop_org, shop, [(sugar, 10, 70)])
    print("Демо-данные загружены")


if __name__ == "__main__":
    main()
