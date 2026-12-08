"""Работа с наименованиями: нормализация и поиск похожих (для защиты от дублей)."""
import re
from difflib import SequenceMatcher

# Организационно-правовые формы — не отличают одну фирму от другой.
LEGAL_FORMS = {
    "ТОВ", "ФОП", "ПП", "ПАТ", "ПРАТ", "АТ", "ДП", "КП", "ТЗОВ", "СПД", "ООО", "ИП", "ЧП", "ОАО", "ЗАО",
    "LLC", "LTD", "GMBH", "AG", "SA", "SAS", "SARL", "SRL", "BV", "NV", "INC", "CORP", "CO", "PLC", "OY", "AB",
}

SIMILARITY = 0.85  # порог похожести нормализованных названий (0..1)


def words(name: str) -> list[str]:
    """Значимые слова названия в верхнем регистре: без кавычек, знаков и правовых форм."""
    return [w for w in re.split(r"[^\w]+", (name or "").upper()) if w and w not in LEGAL_FORMS]


def normalize(name: str) -> str:
    return " ".join(words(name))


def similar(a: str, b: str) -> bool:
    """Похожи ли названия: совпадают без учёта регистра, кавычек и правовой формы,
    или отличаются незначительно (опечатка, окончание)."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= SIMILARITY
