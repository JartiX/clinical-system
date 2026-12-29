"""Локальная проверка переменных полей до обращения к любой модели."""

import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy import select

from .deidentification.masking import _WORD, PRIVATE_HEADER, _personal, scan
from .model_gateway import GatewayError
from .models import Document, SourceFile
from .morphology import analyzer

PRIVACY_MESSAGE = "Запрос не отправлен. Проверьте обезличивание текста и выбранных материалов."

# Морфологический словарь принимает эти анализы за имена, а первая буква
# реплики иногда выглядит как инициал. Исключения не снимают другие риски.
_CLINICAL_WORD = re.compile(r"\b(?:АЛТ|АСТ|Калий)\b")
_REPLICA = re.compile(r"\b(?i:пациент(?:ка)?):[ \t]+[ЯСВУКИАО](?=[ \t]+[а-яё])")
_UUID = re.compile(r"(?i)[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def _places(text: str):
    """Географическое название бывает и в реплике без слова «адрес»."""
    for match in _WORD.finditer(text):
        word = match[0]
        if word.istitle() and len(word) >= 3:
            parsed = analyzer().parse(word)[0]
            if parsed.is_known and "Geox" in parsed.tag and parsed.normal_form != "россия":
                yield match.start(), match.end(), "place"


def _unsafe(text: str, terms: list[str]) -> bool:
    text = unicodedata.normalize("NFC", text).replace("\xa0", " ").replace("\u202f", " ")
    risks = scan(text, terms)
    if risks == ["person"]:
        clarified = _REPLICA.sub(" ", _CLINICAL_WORD.sub(" ", text))
        if clarified != text:
            risks = scan(clarified, terms)
    if risks or _UUID.search(text) or next(_places(text), None):
        return True
    # Короткий местный номер может не подходить под формат полного телефона.
    folded = text.casefold().replace("тел.", "телефон ").replace("полиса", "полис")
    for header in PRIVATE_HEADER.finditer(folded):
        tail = folded[header.end() : header.end() + 24].lstrip()
        if tail.startswith((":", "=")) or sum(c.isdecimal() for c in tail) >= 5:
            return True
    return False


def require_safe_text(
    *texts: str | None, patient_code: str | None = None, aliases: Sequence[str] = ()
) -> None:
    """При угрозе или сбое проверки не раскрывать ни содержимое, ни исключение анализатора."""
    try:
        terms = [*aliases]
        if patient_code:
            terms.append(patient_code)
        unsafe = any(_unsafe(text, terms) for text in texts if text is not None)
    except Exception:  # noqa: BLE001 — ошибка анализатора может включать проверяемый текст.
        unsafe = True
    if unsafe:
        raise GatewayError("privacy")


def screened_synthetic_text(text: str, patient_code: str, aliases: Sequence[str]) -> tuple[str, list]:
    """Скрыть рискованные строки в учебном тексте без смещения координат цитат."""
    try:
        terms = [patient_code, *aliases]
        if not _unsafe(text, terms):
            return text, []
        hits = [*_personal(text, terms), *_places(text)]
        allowed = {
            "person", "dictionary", "patronymic", "latin_name", "record", "address",
            "birth", "phone", "contact", "identifier", "facility", "place",
        }
        if not hits or any(kind not in allowed for _, _, kind in hits):
            raise ValueError()
        ranges = []
        for start, end, _ in sorted(hits):
            left = text.rfind("\n", 0, start) + 1
            right = text.find("\n", end)
            right = len(text) if right == -1 else right
            if ranges and left <= ranges[-1][1]:
                ranges[-1] = ranges[-1][0], max(ranges[-1][1], right)
            else:
                ranges.append((left, right))
        chars = list(text)
        for start, end in ranges:
            chars[start:end] = ["\n" if c == "\n" else "■" for c in text[start:end]]
        masked = "".join(chars)
        if not any(c.isalpha() for c in masked) or _unsafe(masked, terms):
            raise ValueError()
        return masked, ranges
    except Exception:  # noqa: BLE001 — при сомнении передача запрещена
        raise GatewayError("privacy") from None


def sources_match(db, patient, document_ids) -> bool:
    """Проверить принадлежность и класс обоих уровней без чтения содержимого файла."""
    ids = set(document_ids)
    allowed = (
        select(Document.id)
        .join(SourceFile, SourceFile.id == Document.source_file_id)
        .where(
            Document.id.in_(ids),
            Document.patient_id == patient.id,
            Document.data_class == patient.data_class,
            Document.is_current,
            SourceFile.patient_id == patient.id,
            SourceFile.data_class == patient.data_class,
            SourceFile.status == "active",
        )
    )
    return bool(ids) and set(db.scalars(allowed)) == ids
