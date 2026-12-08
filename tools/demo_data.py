"""Демо-данные для показа экранов.

    python -m tools.demo_data

ВНИМАНИЕ: база ACCOUNTING_DSN очищается полностью. Не запускать на рабочей базе.
"""
from datetime import datetime

from core import catalogs, counterparties, db, organizations
from core import documents as docs
from core.documents import ISSUE, PURCHASE, RECEIPT, SALE, Line


def main():
    conn = db.connect()
    db.create_schema(conn)
    keller = organizations.create_organization(conn, "Keller Logistics LLC")   # КЛ
    dubois = organizations.create_organization(conn, "Dubois Trade SARL")      # ДТ
    supplier = counterparties.create_counterparty(conn, "Clara Dubois Coffee Import", "14360570")
    customer = counterparties.create_counterparty(conn, "FOP Daniel Keller", "1759013776")
    main_wh = catalogs.create_warehouse(conn, "WH-01", "Main warehouse (Keller Logistics)")
    branch = catalogs.create_warehouse(conn, "WH-02", "Branch warehouse (Dubois Trade)")
    coffee = catalogs.create_product(conn, "P-001", "Coffee beans 1 kg")
    tea = catalogs.create_product(conn, "P-002", "Green tea 100 g")
    sugar = catalogs.create_product(conn, "P-003", "Cane sugar 500 g")

    def doc(kind, day, org, wh, lines, post=True):
        return docs.create_document(conn, kind, None, datetime(2026, 12, day, 10, 0), wh,
                                    [Line(p, q) for p, q in lines], post=post, organization_id=org,
                                    counterparty_id={PURCHASE: supplier, SALE: customer}.get(kind))

    doc(RECEIPT, 1, keller, main_wh, [(coffee, 100), (tea, 50), (sugar, 200)])   # ввод остатков
    doc(RECEIPT, 1, dubois, branch, [(coffee, 20)])
    doc(SALE, 3, keller, main_wh, [(coffee, 30), (sugar, 20)])
    doc(SALE, 5, keller, main_wh, [(tea, 10)])
    doc(PURCHASE, 5, keller, main_wh, [(coffee, 15)])
    doc(ISSUE, 6, keller, main_wh, [(sugar, 2)])                                  # порча
    doc(SALE, 7, dubois, branch, [(coffee, 5)], post=False)
    print("Демо-данные загружены")


if __name__ == "__main__":
    main()
