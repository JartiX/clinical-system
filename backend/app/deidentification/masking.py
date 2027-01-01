"""Локальная маскировка и повторная проверка передаваемых байтов без журналирования исходных данных."""

import csv
import hashlib
import io
import json
import re
from datetime import date, timedelta
from functools import lru_cache

from app.config import settings
from app.content import get_content, normalize
from app.ingest.splitters import _DATE_PATTERNS, _MONTH_WORDS, _two_digit_year
from app.morphology import analyzer

CODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,39}")
NAME = re.compile(
    r"(?:выписка|беседа родственника|беседа|консультация|осмотр психиатра|документ|анкета)"
    r" [a-f0-9]{16}(?: \d{4}-\d\d-\d\d)?\.(?:csv|txt)"
)
PRIVATE_HEADER = re.compile(
    r"\b(?:адрес|телефон\w*|электронная почта|e-?mail|дата рождения|год рождения|паспорт\w*|"
    r"снилс|полис|номер карты|место работы|город|место жительства)\b"
)
_NAME_WORD = r"[А-ЯЁA-Z][а-яёА-ЯЁa-zA-Z]+(?:-[а-яёА-ЯЁa-zA-Z]+)*"
_INITIALS = r"[А-ЯЁA-Z]\.[ \t]*[А-ЯЁA-Z]\.?"
_SPEAKERS = json.loads((settings.content_dir / "extraction_patterns.json").read_text(encoding="utf-8"))["speakers"]
_PATRONYMIC = r"[А-ЯЁ](?i:[а-яё]+(?:(?:овн|евн)(?:а|ы|е|у|ой)|(?:ович|евич)(?:а|у|ем|е)?))"
_PHONE_GAP = r"[ \u00a0\u202f‑–-]*"
_PHONE_PREFIX = r"(?i:\bтел(?:ефон)?\.?[ \t:№=]*)"
_RULES = {
    "record": r"(?i)\b(?:(?:номер\s+)?(?:мед)?карт[аы]\s*[:№#]?\s*[\w-]*\d[\w-]*|[а-яa-z]{2,12}-\d{5,})\b",
    "birth": r"(?i)\b(?:\d{4}\s*(?:г(?:од[а]?)?\.?\s*(?:рождения|р\.)|г\.р\.)|(?:дата рождения|родил(?:ась|ся)|год рождения)\s*[: ]+\s*(?:в )?[\d./-]+)",
    "facility": r"\b(?i:клиник[аеуы]|больниц[аеуы]|медицинск(?:ий|ом) центр[е]?|гкб|пнд)"
    r"(?:[ \t]*№[ \t]*\d+|[ \t]+[«\"][^»\"\n]+[»\"]|[ \t]+(?P<unquoted>[А-ЯЁA-Z][\w-]+)(?: [А-ЯЁA-Z][\w-]+){0,2})",
    "patronymic": rf"\b(?:{_NAME_WORD}[ \t]+){{0,2}}(?!(?i:основной|головной|душевной)\b){_PATRONYMIC}\b",
    "latin_name": r"\b[A-Z][a-z]{1,}(?:[ -][A-Z][a-z]+){1,3}\b",
    "secret": r"(?i)\b(?:bearer|password|пароль|api[_ -]?key|token|токен|authorization)\s*[:= ]+\S+|(?:sk-|ghp_)[\w-]{8,}",
    "contact": r"(?i)(?<![\w.+-])[\w.+-]+@[\w.-]+|(?:https?://|www\.|t\.me/)\S+|(?<!\w)@[\w.]+",
    "phone": rf"(?:{_PHONE_PREFIX})?(?<!\d)(?:\+?[78][ ()\u00a0\u202f‑–-]*)?\(?\d{{3}}\)?"
    rf"{_PHONE_GAP}\d{{3}}{_PHONE_GAP}\d\d{_PHONE_GAP}\d\d(?!\d)"
    r"|(?<!\d)\d{3}[-‑–]\d{2}[-‑–]\d{2}(?!\d)"
    rf"|{_PHONE_PREFIX}\d(?:{_PHONE_GAP}\d){{4,6}}(?!\d)",
    "identifier": r"(?i)\b(?:снилс|паспорт|полис(?: омс)?|инн|карта №)[ \t:№]*(?:серия[ \t]*)?"
    r"\d(?:[ \t№-]*(?:номер[ \t]*)?\d)*|\b\d{3}-\d{3}-\d{3} \d{2}\b|(?<!\d)\d{9,}(?!\d)",
    "address": r"\b(?:(?i:адрес|проживает(?![ \t]+(?:с|один|одна|совместно|отдельно)\b)|регистрация|улица|город|проспект|переулок)\b[ \t:]+"
    r"|(?i:ул\.|пр-т\.?|пер\.|кв\.|дом №)[ \t]*|(?<!\d[^\S\n])[Гг]\.[ \t]*(?=[А-ЯЁA-Z]))"
    r"[^\n;]+?(?=$|[\n;]|\.[ \t]+(?=(?:Жалоб|Диагноз|Анамнез|Назнач|При[её]м|Рекоменд|Лечение|Состояние))"
    r"|(?<=\d)\.[ \t]+(?=[А-ЯЁA-Z][а-яёa-z]+[: \t]))",
    "person": rf"\b{_NAME_WORD}[ \t]+{_INITIALS}(?![а-яёa-z])|(?<![\w.]){_INITIALS}[ \t]*{_NAME_WORD}"
    r"|\b(?i:псевдоним|ник|имя)[ \t]*[:=][ \t]*[\w-]+(?![ \t]+[А-ЯЁA-Z])\b"
    r"|\b(?i:пациент(?:ка)?)[ \t:№]+[А-ЯЁA-Z0-9]\b"
    rf"|\b(?i:ф\.?[ \t]*и\.?[ \t]*о\.?|фамилия|имя)[ \t:–—-]+(?i:{_NAME_WORD})"
    rf"(?:[ \t]+{_INITIALS}|(?:[ \t]+(?i:{_NAME_WORD})){{0,2}})"
    rf"|\b(?i:{_SPEAKERS['patient']}|{_SPEAKERS['clinician']})[ \t]*[:–—-][ \t]*"
    rf"(?:{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{1,2}}|(?P<surname>[А-ЯЁ](?i:[а-яё]+(?:ов|ев|ин)а?))\b)",
}
_PATTERNS = [(key, re.compile(pattern)) for key, pattern in _RULES.items()]
_WORD = re.compile(r"[а-яёА-ЯЁ]{2,}")
_TAGS = {"Name", "Surn", "Patr"}
_LOCAL_DATES = [
    *_DATE_PATTERNS,
    (
        re.compile(r"(?<!\d)(\d{1,2})([./-])(\d{1,2})\2(\d{4}|\d{2})(?!\d)"),
        lambda m: (m[4] if len(m[4]) == 4 else _two_digit_year(m[4]), m[3], m[1]),
    ),
    (
        re.compile(r"(?<!\d)(\d{4})([./-])(\d{1,2})\2(\d{1,2})(?!\d)"),
        lambda m: (m[1], m[3], m[4]),
    ),
]
_RANGE_START = re.compile(
    r"(?<![\d./-])(\d{1,2})(?:[./](\d{2}))?(?:[-–—]|[ \t]+(?:по|до)[ \t]+)$",
    re.IGNORECASE,
)
_UNCERTAIN_DATE = re.compile(
    r"(?<![^\W_])(?:\d{4}[./-]\d{1,2}[./-]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})"
    r"|(?:0?[1-9]|[12]\d|3[01])[./](?:0[1-9]|1[0-2])"
    r"|(?:(?<=\bс )|(?<=\bпо )|(?<=\bдо )|(?<=\bот )|(?<=\bна ))(?:0?[1-9]|[12]\d|3[01])\.[1-9]"
    r"|\d{1,2}[ \t]+" + _MONTH_WORDS + r"(?:[ \t]+\d{2,4})?)"
    r"(?![^\W_]|[ \t]*(?:%|(?:мг|мкг|г|мл|кг|mg|ml|балл\w*)\b))",
    re.IGNORECASE,
)
_PERIOD = re.compile(
    r"\b(?:январ|феврал|март|апрел|ма[йяюе]|июн|июл|август|сентябр|октябр|ноябр|декабр"
    r"|весн|осен|зим[аыуео]|летом|лето\b)[а-яё]*\b|\b(?:19|20)\d{2}[ \t]*г(?:од\w*\b|\.)",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _medications():
    with (settings.content_dir / "clinical_terms.csv").open(encoding="utf-8-sig", newline="") as file:
        return [
            re.compile(row["pattern"], re.IGNORECASE)
            for row in csv.DictReader(file)
            if row["fact_type"] == "medication"
        ]


def ambiguous_alias(value: str) -> bool:
    """Такие псевдонимы в свободном тексте могут менять отрицание, дозу или название лекарства."""
    word = normalize(value)
    return (
        len(word) <= 1
        or word.isdecimal()
        or word in {"нет", "да", "не", "без", "ад", "чсс", "имт", "сон", "мг", "мл"}
        or any(p.fullmatch(word) for p in _medications())
    )


def _personal(text: str, terms: list[str]):
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            token = match.lastgroup and match[match.lastgroup]
            if token and any(p.fullmatch(token) for p in _medications()):
                continue
            yield *match.span(), kind
    folded = text.replace("ё", "е").replace("Ё", "Е")
    for term in terms:
        if term.strip():
            term = term.strip().replace("ё", "е").replace("Ё", "Е")
            pattern = r"\s+".join(re.escape(part) for part in term.split())
            # Подчёркивание разделяет поля выгрузок. Буквы и цифры внутри слов не заменяем.
            if term[0].isalnum():
                pattern = r"(?<![^\W_])" + pattern
            if term[-1].isalnum():
                pattern += r"(?![^\W_])"
            if term.isdecimal():
                pattern = r"(?<!\d[./:-])" + pattern + r"(?![./:-]\d)"
            for match in re.finditer(pattern, folded, re.IGNORECASE):
                yield *match.span(), "dictionary"
    morph = analyzer()
    for match in _WORD.finditer(text):
        word = match[0]
        if len(word) == 2 and not word.istitle():
            continue
        if word.casefold() == "пол" and (
            text.strip() == word
            or re.match(r"[ \t]*(?:[:–—-]|(?:муж|жен)\w*)", text[match.end() :], re.IGNORECASE)
        ):
            continue
        for variant in morph.parse(word):
            if (
                variant.is_known
                and _TAGS.intersection(variant.tag.grammemes)
                and (variant.score >= 0.4 or word[0].isupper() and variant.score >= 0.05)
            ):
                yield *match.span(), "person"
                break


def scan(text: str, terms: list[str]) -> list[str]:
    """Возвращает только категории риска. Невозможность проверки блокирует передачу."""
    problems = {kind for _, _, kind in _personal(text, terms)}
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200b-\u200f\u202a-\u202e\ufeff\ufffd]", text):
        problems.add("control")
    return sorted(problems)


def _date_matches(text: str):
    # В интервале 2024-01-03-2024-02-01 середина тоже выглядит как дата.
    # Выбираем первое полное совпадение, при равенстве — порядок шаблонов разбора.
    candidates = []
    for priority, (pattern, parts) in enumerate(_LOCAL_DATES):
        for match in pattern.finditer(text):
            try:
                day = date(*map(int, parts(match)))
            except ValueError:
                continue
            if 1800 <= day.year <= 2200:
                start = match.end() - len(match[0].lstrip())
                candidates.append((start, priority, match.end(), day))
    previous = 0
    for start, _, end, day in sorted(candidates):
        if start < previous:
            continue
        short = _RANGE_START.search(text, previous, start)
        if short:
            month = int(short[2] or day.month)
            year = day.year - int(month > day.month)
            first = date(year, month, int(short[1]))
            if first > day:
                raise ValueError("Уточните даты интервала")
            yield short.start(), short.end(2 if short[2] else 1), first
        yield start, end, day
        previous = end


def _uncertain_dates(text: str, dates):
    # Исключаем обе границы уже разобранных интервалов, включая «с 30.12 по 04.01.2025».
    pos = 0
    for start, end, _ in dates:
        yield from _UNCERTAIN_DATE.finditer(text, pos, start)
        pos = end
    yield from _UNCERTAIN_DATE.finditer(text, pos)


def date_warnings(text: str):
    dates = list(_date_matches(text))
    if any(_uncertain_dates(text, dates)):
        yield "Скрыты возможные даты без года или с ошибкой. Уточните их по исходнику."
    if _PERIOD.search(text):
        yield "Проверьте периоды и годы. Сдвиг применяется только к полным датам."


def _dates(text: str, shift: int):
    dates = list(_date_matches(text))
    for match in _uncertain_dates(text, dates):
        yield *match.span(), "[скрыто]"
    for start, end, day in dates:
        raw = text[start:end]
        fmt = "%Y%m%d" if raw.isdigit() and len(raw) == 8 else ("%Y-%m-%d" if raw[4:5] == "-" else "%d.%m.%Y")
        yield start, end, (day + timedelta(days=shift)).strftime(fmt)


def _changes(text: str, terms: list[str], shift: int):
    # Объединение пересекающихся интервалов не даёт оставить хвост длинного идентификатора.
    spans = [(a, b, "[скрыто]") for a, b, _ in _personal(text, terms)]
    if shift:
        spans.extend(_dates(text, shift))
    merged = []
    for a, b, replacement in sorted(spans):
        if merged and a < merged[-1][1]:
            start, end, _ = merged.pop()
            merged.append((start, max(b, end), "[скрыто]"))
        else:
            merged.append((a, b, replacement))
    return merged


def redact(text: str, terms: list[str], shift: int) -> str:
    chunks = []
    pos = 0
    for start, end, replacement in _changes(text, terms, shift):
        chunks.extend((text[pos:start], replacement))
        pos = end
    return "".join(chunks) + text[pos:]


def original_span(text: str, terms: list[str], shift: int, start: int, end: int) -> tuple[int, int] | None:
    """Полуинтервал цитаты в исходнике. Частичное совпадение с заменой неоднозначно."""
    if not 0 <= start < end:
        return None
    left, right = start, end
    offset = 0
    for a, b, replacement in _changes(text, terms, shift):
        new_start = a + offset
        new_end = new_start + len(replacement)
        delta = len(replacement) - (b - a)
        if new_start < start < new_end or new_start < end < new_end:
            return None
        if start >= new_end:
            left -= delta
        if end >= new_end:
            right -= delta
        offset += delta
    return (left, right) if right <= len(text) else None


def digest(code: str, files: list[tuple[str, bytes]]) -> str:
    body = [1, code, [[name, data.decode("utf-8")] for name, data in files]]
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def field_terms(header: str, terms: list[str], answer: str | None = None) -> list[str]:
    """Псевдоним может совпасть с частицей «ли» в вопросе или словом из шкалы."""
    content = get_content()
    key = normalize(header)
    if answer is None:
        return [] if key in content.item_index or key in content.column_roles else terms
    item = content.item_index.get(key)
    if item:
        scale = content.instruments[item[0]].answer_scale
        if scale and normalize(answer) in content.answer_scales[scale]:
            return []
    return terms


def verify_package(
    code: str,
    files: list[tuple[str, bytes]],
    approval: str,
    terms: list[str] | None = None,
) -> None:
    if not CODE.fullmatch(code) or not files or len({n for n, _ in files}) != len(files):
        raise ValueError("Некорректный состав пакета")
    if digest(code, files) != approval:
        raise ValueError("Содержимое не совпадает с подтверждённым отчётом")
    terms = terms or []
    if scan(code, terms):
        raise ValueError("Проверьте код пациента")
    for name, data in files:
        if not NAME.fullmatch(name) or not data.strip():
            raise ValueError("Недопустимый файл")
        text = data.decode("utf-8")
        if name.endswith(".csv"):
            try:
                rows = csv.reader(io.StringIO(text, newline=""), strict=True)
                header = next(rows)
                columns = list(map(normalize, header))
                if (
                    not columns
                    or "" in columns
                    or len(columns) != len(set(columns))
                    or any(scan(v, field_terms(v, terms)) for v in header)
                ):
                    raise ValueError("Проверьте заголовок таблицы")
                private = [i for i, label in enumerate(columns) if PRIVATE_HEADER.search(label)]
                aliases = [i for i, label in enumerate(columns) if label in {"имя", "имя (псевдоним)"}]
                count = 0
                for row in rows:
                    if len(row) != len(header) or any(
                        scan(v, field_terms(header[i], terms, v)) for i, v in enumerate(row)
                    ):
                        raise ValueError("Проверьте ячейки таблицы")
                    if any(row[i] != code for i in aliases) or any(
                        row[i].strip() not in {"", "[скрыто]"} for i in private
                    ):
                        raise ValueError("Проверьте идентификаторы таблицы")
                    count += 1
                if not count:
                    raise ValueError("Нет строк в таблице")
            except (csv.Error, StopIteration) as error:
                raise ValueError("Неверная структура таблицы") from error
        elif scan(text, terms):
            raise ValueError("Проверьте текст документа")
