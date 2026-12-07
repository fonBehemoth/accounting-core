class AccountingError(Exception):
    """Базовая ошибка ядра."""


class NegativeBalanceError(AccountingError):
    """Проведение или отмена проведения увела бы остаток в минус."""

    def __init__(self, shortages):
        # shortages: по одной записи на пару склад+товар — первый документ, после которого
        # остаток ушёл бы в минус: warehouse, product, period, balance, doc_type, number, day_order
        self.shortages = shortages
        names = {"receipt": "Приход", "issue": "Расход"}
        lines = [
            f"склад «{s['warehouse']}», товар «{s['product']}»: после документа "
            f"«{names.get(s['doc_type'], s['doc_type'])} {s['number']}» "
            f"от {s['period']:%d.%m.%Y} (№ {s['day_order']} в дне) остаток стал бы {s['balance']}"
            for s in shortages
        ]
        super().__init__("Недостаточно товара. " + "; ".join(lines))


class DocumentError(AccountingError):
    """Ошибка в данных документа."""
