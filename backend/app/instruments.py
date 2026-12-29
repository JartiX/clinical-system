"""Опубликованные опросники и воспроизводимый выбор ключа при проверке анкет."""

from dataclasses import dataclass, replace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .content import Content, ContentError, Instrument, get_content, normalize
from .deidentification.masking import PRIVATE_HEADER
from .models import InstrumentEdition


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Answer(Schema):
    label: str = Field(min_length=1, max_length=200)
    score: Annotated[int, Field(ge=0, le=1000)] | None


class Questionnaire(Schema):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=200)
    scoring: Literal["sum"] | None
    items: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        min_length=1, max_length=500
    )
    answers: list[Answer] = Field(max_length=100)


def supplied(content: Content, code: str) -> Questionnaire | None:
    inst = content.instruments.get(code)
    if not inst:
        return None
    scale = content.answer_scales.get(inst.answer_scale, {})
    keyed = (
        inst.scoring == "sum"
        and scale
        and all(score is not None for _, score in scale.values())
    )
    return Questionnaire(
        code=code,
        name=inst.name,
        scoring="sum" if keyed else None,
        items=[inst.items[n] for n in sorted(inst.items)],
        answers=[
            Answer(label=label, score=score if keyed else None)
            for label, score in scale.values()
        ],
    )


def originals(db: Session):
    return {
        row.code: row
        for row in db.scalars(select(InstrumentEdition).filter_by(version=1))
    }


def _headers(db: Session):
    # Ранее использованный заголовок не должен изменить смысл при повторном импорте старой формы.
    return {
        normalize(title): code
        for code, items in db.execute(
            select(InstrumentEdition.code, InstrumentEdition.payload["items"])
        )
        for title in items
    }


def seed_instruments(db: Session, content: Content) -> int:
    """Закрепить поставку один раз. Версия 1 от эксперта остаётся пользовательской."""
    db.execute(text("LOCK TABLE instrument_edition IN SHARE ROW EXCLUSIVE MODE"))
    existing = originals(db)
    occupied = _headers(db)
    added = 0
    for code, inst in content.instruments.items():
        if code in existing:
            continue
        form = supplied(content, code)
        if any(normalize(other) == normalize(code) for other in existing):
            raise ContentError(f"Код поставочного опросника {code} уже используется")
        for previous in existing.values():
            if not previous.defaults:
                continue
            if (
                inst.loinc_total
                and inst.loinc_total == previous.defaults["loinc_total"]
            ):
                raise ContentError(f"Код измерения опросника {code} уже используется")
            if (
                inst.answer_scale
                and inst.answer_scale == previous.defaults["answer_scale"]
                and form.model_dump()["answers"] != previous.payload["answers"]
            ):
                raise ContentError(
                    f"Шкала опросника {code} отличается от закреплённой под этим именем"
                )
        for title in form.items:
            key = normalize(title)
            if (
                key in occupied and occupied[key] != code
            ) or key in content.column_roles:
                raise ContentError(
                    f"Заголовок поставочного опросника {code} уже используется"
                )
            occupied[key] = code
        defaults = {
            "answer_scale": inst.answer_scale,
            "loinc_total": inst.loinc_total,
            "consultation_threshold": inst.consultation_threshold,
            "demo_domains": {str(n): domain for n, domain in inst.demo_domains.items()},
            "demo_headers": {
                k: no
                for k, (owner, no) in content.item_index.items()
                if owner == code and k.startswith("[демо] ")
            },
        }
        row = InstrumentEdition(
            code=code,
            version=1,
            payload=form.model_dump(),
            defaults=defaults,
            author="Поставка",
            reason="Исходная таблица",
        )
        db.add(row)
        existing[code] = row
        added += 1
    db.flush()
    return added


def current_editions(db: Session):
    latest = (
        select(
            InstrumentEdition.code, func.max(InstrumentEdition.version).label("version")
        )
        .group_by(InstrumentEdition.code)
        .subquery()
    )
    return db.scalars(
        select(InstrumentEdition)
        .join(
            latest,
            (InstrumentEdition.code == latest.c.code)
            & (InstrumentEdition.version == latest.c.version),
        )
        .order_by(InstrumentEdition.code)
    ).all()


def score_max(form: dict) -> int | None:
    if form["scoring"] == "sum" and form["answers"]:
        return len(form["items"]) * max(answer["score"] for answer in form["answers"])
    return None


def standard_maxima(db: Session | None):
    """Пределы штатных шкал для проверки числовых измерений в тексте."""
    if db is not None:
        if "standard_maxima" not in db.info:
            db.info["standard_maxima"] = {
                row.defaults["loinc_total"]: score_max(row.payload)
                for row in originals(db).values()
                if row.defaults and row.defaults["loinc_total"]
            }
        if db.info["standard_maxima"]:
            return db.info["standard_maxima"]
    content = get_content()
    return {
        i.loinc_total: score_max(supplied(content, i.code).model_dump())
        for i in content.instruments.values()
        if i.loinc_total
    }


def loinc(form: dict, original: InstrumentEdition | None):
    if not original or not original.defaults:
        return None
    if all(
        original.payload[key] == form[key] for key in ("items", "answers", "scoring")
    ):
        return original.defaults["loinc_total"]
    return None


def check_definition(form: Questionnaire, db: Session):
    """Проверка по тем же ключам, по которым распознаются колонки при загрузке."""
    base = get_content()
    origin = originals(db).get(form.code)
    if origin and origin.defaults and len(form.items) != len(origin.payload["items"]):
        raise ValueError(
            f"В поставочном опроснике должно остаться {len(origin.payload['items'])} пунктов"
        )
    if form.scoring == "sum":
        if len(form.answers) < 2 or any(a.score is None for a in form.answers):
            raise ValueError(
                "Для суммы задайте не менее двух вариантов и балл у каждого"
            )
    elif any(a.score is not None for a in form.answers):
        raise ValueError("Для опросника без ключа оставьте все баллы пустыми")
    for label in [form.name, *form.items, *(a.label for a in form.answers)]:
        key = normalize(label)
        if (
            not key
            or key.startswith(("=", "+", "-", "@"))
            or any(ord(c) < 32 for c in label)
        ):
            raise ValueError(
                "Проверьте пустые подписи, знаки формул и управляющие символы"
            )
    if len({normalize(a.label) for a in form.answers}) != len(form.answers):
        raise ValueError("Варианты ответа не должны повторяться")

    occupied = _headers(db)
    codes = set(occupied.values())
    if any(
        normalize(code) == normalize(form.code) and code != form.code for code in codes
    ):
        raise ValueError("Похожий код опросника уже занят")
    seen = set()
    for no, title in enumerate(form.items, 1):
        key = normalize(title)
        if key in seen:
            raise ValueError(f"Пункт {no} повторяет другой заголовок")
        if PRIVATE_HEADER.search(key):
            raise ValueError(f"Пункт {no} совпадает с полем персональных данных")
        if key in base.column_roles or key.startswith("[демо]"):
            raise ValueError(
                f"Пункт {no} совпадает со служебным или демонстрационным заголовком"
            )
        if key in occupied and occupied[key] != form.code:
            raise ValueError(f"Пункт {no} уже используется в опроснике {occupied[key]}")
        seen.add(key)


@dataclass
class PublishedInstrument(Instrument):
    version: int = 1


def _published(row: InstrumentEdition, original: InstrumentEdition | None):
    form = Questionnaire.model_validate(row.payload)
    defaults = (original.defaults if original else None) or {}
    scale = {normalize(a.label): (a.label, a.score) for a in form.answers}
    scale_id = f"{row.code}:v{row.version}" if scale else None
    if row.defaults:
        scale_id = row.defaults["answer_scale"]
    inst = PublishedInstrument(
        code=form.code,
        name=form.name,
        answer_scale=scale_id,
        scoring=form.scoring,
        item_count=len(form.items),
        loinc_total=loinc(row.payload, original),
        consultation_threshold=defaults.get("consultation_threshold")
        if loinc(row.payload, original)
        else None,
        items=dict(enumerate(form.items, 1)),
        demo_domains={
            int(no): domain for no, domain in defaults.get("demo_domains", {}).items()
        },
        version=row.version,
    )
    return inst, scale


def with_instruments(db: Session, content: Content) -> Content:
    """Один снимок на партию файлов. Общие таблицы и разделяемые шкалы не изменяем."""
    initial = originals(db)
    if not initial:
        seed_instruments(db, content)
        initial = originals(db)
    result = replace(
        content,
        instruments={},
        answer_scales=content.answer_scales.copy(),
        item_index={},
    )
    for row in current_editions(db):
        origin = initial.get(row.code)
        inst, scale = _published(row, origin)
        result.instruments[row.code] = inst
        if inst.answer_scale:
            result.answer_scales[inst.answer_scale] = scale
        if origin and origin.defaults:
            for header, no in origin.defaults.get("demo_headers", {}).items():
                result.item_index[header] = (row.code, no)
        for no, title in inst.items.items():
            key = normalize(title)
            if key in content.column_roles or key in result.item_index:
                raise ContentError(f"Заголовок опросника {row.code} уже используется")
            result.item_index[key] = (row.code, no)
    return result


def scoring_key(value: dict, db: Session | None):
    """Для записей до появления редактора доступна только закреплённая поставка."""
    code, version = value.get("instrument"), value.get("instrument_version", 1)
    if (
        db is None
        or not isinstance(code, str)
        or type(version) is not int
        or not 1 <= version <= 2**31 - 1
    ):
        return None, {}
    keys = db.info.setdefault("instrument_keys", {})
    if (code, version) not in keys:
        origin = db.scalar(select(InstrumentEdition).filter_by(code=code, version=1))
        if not origin:
            return None, {}
        row = (
            origin
            if version == 1
            else db.scalar(
                select(InstrumentEdition).filter_by(code=code, version=version)
            )
        )
        if not row:
            return None, {}
        keys[code, version] = (_published(row, origin), bool(origin.defaults))
    key, from_supply = keys[code, version]
    if "instrument_version" not in value and not from_supply:
        return None, {}
    return key
