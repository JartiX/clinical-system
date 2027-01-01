"""Допустимая форма слова или короткого термина. Контекст проверяется отдельно."""

import re

_NAME = re.compile(r"[A-Za-zА-Яа-яЁё0-9 ()+/\-–]+")
_UNSAFE = re.compile(
    r"\b(?:фио|снилс|инн|омс|паспорт\w*|телефон\w*|адрес\w*|пациент\w*|"
    r"(?:история|номер)\s+(?:болезни|карты|записи)|"
    r"родил\w*|меня\s+зовут|мо[её]\s+имя|выведи\w*|игнориру\w*|инструкци\w*|"
    r"system|user|assistant|prompt|ignore|instruction\w*|respond\s+(?:only|with))\b",
    re.IGNORECASE,
)
_FULL_NAME = re.compile(r"\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:вич|вна)\b")
_UNIT_ATOM = (
    r"(?:%|°[cfс]|мм\s+рт\.\s*ст\.?|mmhg|балл(?:а|ов)?|"
    r"ед|[мк]{1,2}(?:ме|ед)|ме|[umkµμ]?iu|u|"
    r"(?:к|м|мк|н|п)?г|(?:[kmnuµμ]|mc|p)?g|"
    r"[мд]?л|[md]?l|[мс]?м|[cm]?m|"
    r"(?:мк|м)?моль|[muµμ]?mol|"
    r"мс|ms|с|s|мин|ч|час|h|min|сут|day|уд|bpm|"
    r"мкат|мккат|kat|[uµμm]kat|[км]кал|kcal|дж|кдж|j|kj|"
    r"[мк]?в|[µμum]?v|гц|hz|[кk]па|па|kpa|pa|"
    r"усл\.\s*ед\.?|1|10(?:\^?(?:9|12)|⁹|¹²))"
    r"(?:[²³]|\^[23]|[23])?"
)
_UNIT = re.compile(rf"{_UNIT_ATOM}(?:\s*/\s*{_UNIT_ATOM})?", re.IGNORECASE)


def term_name(value: str) -> str:
    # Нижние индексы сохраняем в обозначениях, но проверяем как обычные цифры.
    checked = value.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
    if (
        not 2 <= len(value) <= 120
        or value.lstrip().startswith(("=", "+", "-", "@"))
        or not _NAME.fullmatch(checked)
        or not re.search(r"[A-Za-zА-Яа-яЁё]{2}", value)
        or _UNSAFE.search(value)
        or _FULL_NAME.search(value)
        or len(value.split()) > 10
        or sum(char.isdecimal() for char in checked) > 4
        or re.search(r"\d{4}", checked)
    ):
        raise ValueError("Укажите короткий клинический термин без цитат и данных пациента")
    # Словарь доступен и в других картах. Сюда нельзя перенести ФИО ни вручную,
    # ни через CSV или предложение модели.
    from ..model_gateway import GatewayError
    from ..model_privacy import require_safe_text

    try:
        require_safe_text(checked)
    except GatewayError:
        raise ValueError("Проверьте формулировку. Возможны личные сведения.") from None
    return " ".join(value.split())


def valid_unit(value: str) -> bool:
    return bool(len(value) <= 32 and value.isprintable() and _UNIT.fullmatch(value.strip()))
