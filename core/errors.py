class AccountingError(Exception):
    """Базовая ошибка ядра."""


def _qty(value) -> str:
    """Количество без лишних нулей: 10.000 -> 10, 2.500 -> 2.5."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class NegativeBalanceError(AccountingError):
    """Проведение или отмена проведения увела бы остаток в минус."""

    def __init__(self, shortages, reason: str = ""):
        # shortages: по одной записи на пару склад+товар — первый документ, после которого
        # остаток ушёл бы в минус: organization, warehouse, product, period, balance, doc_type, number, day_order
        self.shortages = shortages
        names = {"purchase": "Поступление", "sale": "Реализация",
                 "receipt": "Оприходование", "issue": "Списание"}
        lines = [
            f"Организация «{s['organization']}», склад «{s['warehouse']}», товар «{s['product']}»: после документа "
            f"«{names.get(s['doc_type'], s['doc_type'])} {s['number']}» "
            f"от {s['period']:%d.%m.%Y} (№ {s['day_order']} в дне) остаток стал бы {_qty(s['balance'])}."
            for s in shortages
        ]
        super().__init__((reason + "\n" if reason else "") + "Недостаточно товара.\n" + "\n".join(lines))


class DocumentError(AccountingError):
    """Ошибка в данных документа."""


class DuplicateDocumentError(DocumentError):
    """Возможно, этот документ поставщика уже введён; нужно подтверждение пользователя.

    matches: [{"id", "number", "doc_date", "supplier_doc_number", "supplier_doc_date"}]
    """

    def __init__(self, matches: list[dict]):
        self.matches = matches
        lines = [f"{m['number']} от {m['doc_date']:%d.%m.%Y} (документ поставщика № {m['supplier_doc_number']}"
                 + (f" от {m['supplier_doc_date']:%d.%m.%Y}" if m["supplier_doc_date"] else "") + ")"
                 for m in matches]
        super().__init__("Возможно, этот документ поставщика уже введён: " + "; ".join(lines)
                         + ". Всё равно сохранить?")
