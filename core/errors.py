class AccountingError(Exception):
    """Базовая ошибка ядра."""


class NegativeBalanceError(AccountingError):
    """Проведение или отмена проведения увела бы остаток в минус."""

    def __init__(self, shortages):
        # shortages: список словарей warehouse, product, period, balance
        self.shortages = shortages
        lines = [
            f"склад «{s['warehouse']}», товар «{s['product']}»: "
            f"на {s['period']:%d.%m.%Y %H:%M:%S} остаток стал бы {s['balance']}"
            for s in shortages
        ]
        super().__init__("Недостаточно товара. " + "; ".join(lines))


class DocumentError(AccountingError):
    """Ошибка в данных документа."""
