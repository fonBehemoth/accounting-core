"""Замер скорости на большом объёме.

Заполняет отдельную базу (ACCOUNTING_BENCH_DSN, по умолчанию accounting_bench — будет очищена)
синтетическими данными и замеряет основные операции.

    python -m tools.benchmark [число_документов]
"""
import os
import sys
import time
from datetime import date, datetime, timedelta

from core import db, register as reg
from core import documents as docs
from core.documents import ISSUE, Line

DSN = os.environ.get("ACCOUNTING_BENCH_DSN",
                     "postgresql://postgres:postgres@localhost:5432/accounting_bench")
LINES = 10
WAREHOUSES = 5
PRODUCTS = 1000
START = date(2025, 1, 1)
DAYS = 730


def fill(conn, n_docs: int) -> None:
    db.create_schema(conn)
    with conn.transaction():
        conn.execute("INSERT INTO catalog_warehouse (code, name) "
                     "SELECT 'WH-' || g, 'Warehouse ' || g FROM generate_series(1, %s) g", (WAREHOUSES,))
        conn.execute("INSERT INTO catalog_product (code, name) "
                     "SELECT 'P-' || g, 'Product ' || g FROM generate_series(1, %s) g", (PRODUCTS,))
        conn.execute("INSERT INTO catalog_organization (name, prefix) VALUES ('Keller Logistics', 'КЛ')")
        # Документ 1: начальный приход всего на все склады в первый день.
        # Стоимость синтетики: 10 за единицу, поэтому средняя всегда 10.
        conn.execute("INSERT INTO document (doc_type, number, organization_id, doc_date, warehouse_id, day_order, "
                     "posted, currency_id) "
                     "SELECT 'receipt', 'INIT-' || w, 1, %s, w, w, true, 1 FROM generate_series(1, %s) w",
                     (START, WAREHOUSES))
        conn.execute("INSERT INTO reg_stock_movement "
                     "SELECT w, p, %s, 'receipt', 1, w, p, 1000000, 10000000 "
                     "FROM generate_series(1, %s) w, generate_series(1, %s) p",
                     (START, WAREHOUSES, PRODUCTS))
        # Остальные: случайные приходы/расходы малых количеств по дням.
        # 10%% строк — по одному «горячему» товару (product 1), чтобы проверить худший случай.
        conn.execute("""
            INSERT INTO document (doc_type, number, organization_id, doc_date, warehouse_id, day_order, posted,
                                  currency_id)
            SELECT CASE WHEN g %% 3 = 0 THEN 'receipt' ELSE 'issue' END, 'D-' || g, 1,
                   %(start)s::date + 1 + (g - 1) * %(days)s / %(n)s,
                   1 + g %% %(wh)s,
                   %(wh)s + g, true, 1
            FROM generate_series(1, %(n)s) g
        """, {"start": START, "days": DAYS - 1, "n": n_docs, "wh": WAREHOUSES})
        conn.execute("""
            INSERT INTO reg_stock_movement
            SELECT d.id, l, d.doc_day,
                   CASE d.doc_type WHEN 'receipt' THEN 'receipt' ELSE 'expense' END,
                   d.organization_id, d.warehouse_id,
                   CASE WHEN l = 1 THEN 1 ELSE 2 + (d.id * 7 + l * 13) %% (%(p)s - 1) END,
                   1 + (d.id + l) %% 5, 10 * (1 + (d.id + l) %% 5)
            FROM document d, generate_series(1, %(lines)s) l
            WHERE d.number LIKE 'D-%%'
        """, {"p": PRODUCTS, "lines": LINES})
        conn.execute("""
            INSERT INTO reg_stock_totals
            SELECT date_trunc('month', period)::date, organization_id, warehouse_id, product_id,
                   coalesce(sum(quantity) FILTER (WHERE movement = 'receipt'), 0),
                   coalesce(sum(quantity) FILTER (WHERE movement = 'expense'), 0),
                   coalesce(sum(amount) FILTER (WHERE movement = 'receipt'), 0),
                   coalesce(sum(amount) FILTER (WHERE movement = 'expense'), 0)
            FROM reg_stock_movement GROUP BY 1, 2, 3, 4
        """)
        conn.execute("SELECT setval('document_id_seq', (SELECT max(id) FROM document))")
    conn.execute("ANALYZE")


def timed(label, fn, repeat=5):
    best = None
    for _ in range(repeat):
        t = time.perf_counter()
        fn()
        dt = time.perf_counter() - t
        best = dt if best is None else min(best, dt)
    print(f"{label:<70} {best * 1000:8.1f} мс")


def main():
    n_docs = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000
    conn = db.connect(DSN)
    t = time.perf_counter()
    fill(conn, n_docs)
    mv = conn.execute("SELECT count(*) AS n FROM reg_stock_movement").fetchone()["n"]
    hot = conn.execute("SELECT count(*) AS n FROM reg_stock_movement "
                       "WHERE organization_id = 1 AND warehouse_id = 1 AND product_id = 1").fetchone()["n"]
    print(f"Заполнено за {time.perf_counter() - t:.0f} с: документов {n_docs + WAREHOUSES}, "
          f"движений {mv}, у горячего сочетания организация+склад+товар {hot} движений")

    last_day = START + timedelta(days=DAYS)

    def post_issue(when: date, product: int):
        doc = docs.create_document(conn, ISSUE, None,
                                   datetime.combine(when, datetime.min.time()), 1,
                                   [Line(product, 1)] if product == 1 else
                                   [Line(product + i, 1) for i in range(LINES)], post=True)
        return doc

    timed("Проведение расхода текущим днём (10 строк)", lambda: post_issue(last_day, 2))
    timed("Проведение расхода текущим днём, горячий товар", lambda: post_issue(last_day, 1))
    timed("Проведение расхода задним числом -1 год (10 строк)",
          lambda: post_issue(last_day - timedelta(days=365), 2))
    timed("Проведение расхода задним числом -1 год, горячий товар",
          lambda: post_issue(last_day - timedelta(days=365), 1))
    timed("Проведение расхода задним числом -2 года, горячий товар",
          lambda: post_issue(START + timedelta(days=1), 1))
    # Худший случай для себестоимости: приход задним числом по другой цене меняет стоимость
    # всех более поздних расходов горячего товара (каждый раз — новая цена, чтобы пересчёт был).
    price = iter(range(11, 100))
    timed("Приход задним числом -1 год по другой цене, горячий товар (пересчёт расходов)",
          lambda: docs.create_document(conn, docs.RECEIPT, None,
                                       datetime.combine(last_day - timedelta(days=365), datetime.min.time()), 1,
                                       [Line(1, 1000, next(price))], post=True), repeat=3)
    timed("Остаток одного товара на дату (середина месяца)",
          lambda: reg.balance(conn, 1, 1, date(2026, 6, 15)))
    timed("Остатки всех товаров всех складов на дату (5000 строк)",
          lambda: reg.balances(conn, date(2026, 6, 15)), repeat=3)
    timed("Остатки и обороты всех товаров за месяц",
          lambda: reg.turnovers(conn, date(2026, 6, 1), date(2026, 6, 30)), repeat=3)
    timed("Остатки и обороты всех товаров за год",
          lambda: reg.turnovers(conn, date(2025, 3, 15), date(2026, 3, 14)), repeat=3)
    conn.close()


if __name__ == "__main__":
    main()
