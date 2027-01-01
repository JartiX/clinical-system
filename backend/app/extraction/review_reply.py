"""Проверка формы ответа, изоляция дефектов и повторная сверка без передачи ошибочных данных."""

import json
from dataclasses import dataclass, field

from .review_changes import Observation
from .review_discovery import Missing


@dataclass
class Reply:
    corrections: dict[int, list[Observation]] = field(default_factory=dict)
    additions: list[Missing] = field(default_factory=list)
    omit: set[int] = field(default_factory=set)
    conflicts: set[int] = field(default_factory=set)
    incomplete: bool = False

    @classmethod
    def parse(cls, raw, *, records: int, terms: int) -> "Reply":
        if not isinstance(raw, list):
            raise TypeError()
        result = cls()
        for value in raw:
            try:
                result._add(value, records, terms)
            except (TypeError, ValueError):
                result.incomplete = True
        return result

    def _add(self, value, records, terms):
        if not isinstance(value, dict):
            raise TypeError()
        if "term" in value:
            index = value["term"]
            if (
                type(index) is not int or not 0 <= index < terms
                or set(value) != {"term", "skip"} or not isinstance(value["skip"], bool)
            ):
                raise ValueError()
            if value["skip"]:
                self.omit.add(index)
        elif "missing" in value:
            self.additions.append(Missing.model_validate(value))
        else:
            note = Observation.model_validate(value)
            if note.i >= records:
                raise ValueError()
            group = self.corrections.setdefault(note.i, [])
            if not compatible(group, note):
                self.conflicts.add(note.i)
                raise ValueError()
            if note not in group:
                group.append(note)


def compatible(group: list[Observation], note: Observation) -> bool:
    """Совместимые уточнения одного номера изменяют независимые свойства."""
    incoming = note.model_dump(exclude_none=True, exclude={"issue", "i"})
    for prior in group:
        if note == prior:
            continue
        existing = prior.model_dump(exclude_none=True, exclude={"issue", "i"})
        if not (note.advice and prior.advice) and (
            note.advice and prior.issue == "author" or prior.advice and note.issue == "author"
        ):
            continue
        if note.issue == "incomplete" and not incoming or prior.issue == "incomplete" and not existing:
            continue
        if not existing or not incoming or note.issue == prior.issue or note.advice or prior.advice:
            return False
        if any(existing[key] != incoming[key] for key in existing.keys() & incoming.keys()):
            return False
    return True


def parse_review(answer: str, plan) -> Reply:
    raw = json.loads(answer)["findings"]
    return Reply.parse(raw, records=len(plan.records), terms=len(plan.terms))


def retry_prompt(prompt: str) -> str:
    """Повтор содержит только ранее разрешённые данные. Сырой ответ к ним не добавляем."""
    return (
        "Повтори сверку целиком. В прошлый раз ответ не прошёл проверку формата. "
        "Сократи вывод. Не переписывай документы в поля, используй номера и короткие дословные значения. "
        "Для каждого missing обязательны subject и author. Если установить их нельзя, используй "
        "subject=unclear или author=unknown. Не додумывай данные. Для одного i верни одно решение. "
        "Не добавляй свободные ключи. Не выводи date. Если схема длиннее 128 символов, "
        "верни только i и issue=dose, без dose. Не пиши advice=incomplete. Достаточно issue=incomplete. "
        "Для нового лекарства укажи только явно подтверждённое действие, "
        "а при отсутствии глагола и заголовка — mention. Только полный JSON.\n" + prompt
    )
