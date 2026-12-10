"""Расчёт сумм документа: суммы строк, НДС, пересчёт в основную валюту.

Правила (предложены Claude 10.12.2026, проверит Виктор):
- сумма строки = количество × цена, с округлением до копеек валюты документа;
- НДС считается ОДИН раз на документ по каждой ставке — от суммы строк с этой ставкой —
  и раскладывается по строкам пропорционально их суммам так, чтобы строки в сумме давали
  ровно итог (метод наибольших остатков). Так накладная и налоговая накладная совпадают до копейки;
- цена с НДС: НДС = сумма × ставка / (100 + ставка); цена без НДС: НДС = сумма × ставка / 100;
- суммы в основной валюте считаются так же: итог пересчитывается один раз и раскладывается.

Модуль не обращается к базе: на входе числа, на выходе числа.
"""
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal


def round_money(value, decimals: int) -> Decimal:
    return Decimal(value).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def distribute(total: Decimal, weights: list[Decimal], decimals: int) -> list[Decimal]:
    """Раскладывает total по весам так, чтобы сумма частей была ровно total."""
    if not weights:
        return []
    weight_sum = sum(weights)
    unit = Decimal(1).scaleb(-decimals)
    if weight_sum == 0:
        return [total] + [Decimal(0).quantize(unit)] * (len(weights) - 1)
    exact = [total * w / weight_sum for w in weights]
    parts = [e.quantize(unit, rounding=ROUND_FLOOR) for e in exact]
    rest = int((total - sum(parts)) / unit)
    # Остаток копеек — строкам с наибольшей отброшенной частью (при равенстве — первым).
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - parts[i]), i))
    for i in order[:rest]:
        parts[i] += unit
    return parts


@dataclass
class LineIn:
    quantity: Decimal
    price: Decimal
    vat_percent: Decimal | None  # None — без НДС / не облагается
    vat_group: object  # ключ группы для расчёта НДС (id ставки)


@dataclass
class LineOut:
    amount: Decimal       # сумма строки в валюте документа (как в документе: с НДС или без)
    vat_amount: Decimal   # НДС строки в валюте документа
    net_amount: Decimal   # сумма без НДС в валюте документа
    net_base: Decimal     # сумма без НДС в основной валюте
    vat_base: Decimal     # НДС в основной валюте


def calculate(lines: list[LineIn], prices_include_vat: bool, decimals: int,
              rate: Decimal = Decimal(1), multiplicity: int = 1, base_decimals: int = 2) -> list[LineOut]:
    amounts = [round_money(ln.quantity * ln.price, decimals) for ln in lines]
    vats = [Decimal(0).quantize(Decimal(1).scaleb(-decimals))] * len(lines)
    groups: dict = {}
    for i, ln in enumerate(lines):
        if ln.vat_percent:
            groups.setdefault(ln.vat_group, []).append(i)
    for idx in groups.values():
        p = lines[idx[0]].vat_percent
        base = sum(amounts[i] for i in idx)
        total_vat = round_money(base * p / (100 + p) if prices_include_vat else base * p / 100, decimals)
        for i, v in zip(idx, distribute(total_vat, [amounts[i] for i in idx], decimals)):
            vats[i] = v
    nets = [a - v if prices_include_vat else a for a, v in zip(amounts, vats)]
    factor = Decimal(rate) / multiplicity
    net_base = distribute(round_money(sum(nets) * factor, base_decimals), nets, base_decimals)
    vat_base = distribute(round_money(sum(vats) * factor, base_decimals), vats, base_decimals)
    return [LineOut(a, v, n, nb, vb) for a, v, n, nb, vb in zip(amounts, vats, nets, net_base, vat_base)]
