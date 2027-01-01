"""Проверка цепочек по пронумерованным предложениям источника."""

import re
from dataclasses import dataclass
from itertools import pairwise

from ..model_gateway import GatewayError
from .chain_protocol import (
    _CONTEXT,
    _DATA,
    _KINDS,
    _TYPES,
    _dump,
    _group,
    _id,
    _request,
)

_VERIFY_CONTEXT = 24000
_REJECTIONS = {"unrelated", "uncertain", "insufficient"}
_VERIFY = """Проверка групп
По исходным записям вынеси явный вердикт ровно один раз по каждой группе.
Если связь поддерживается протоколом, статус confirmed. Сохрани все звенья, относящиеся к
этому наблюдению, минимум два, даже если описание группы стало длиннее или даты далеки.
Для каждого звена укажи идентификатор ориентира и идентификаторы соседних предложений,
которые вместе дословно подтверждают его. Не переписывай цитаты. Включай говорящего,
отрицание и условия, если они находятся в соседнем предложении. Порядок звеньев — по смыслу
или времени. Неподтверждающие ориентиры этой группы перечисли в excluded.
Кратко объясни по-русски, что связывает звенья. При каждом утверждении ставь [ID ориентира]
перед знаком препинания. Используй все включённые ориентиры, никаких ссылок на исключённые
записи и утверждений без основания. Если подтверждённой связи из двух звеньев нет, верни
статус rejected и причину: unrelated (разные предметы или периоды), uncertain (неясно),
insufficient (недостаточно свидетельств).
В записи группы источники перечислены с относительными днями документа. Поля before и after
содержат соседние реплики для понимания контекста и не имеют идентификаторов предложений.
Верни только JSON {"links":[{"group":"ID группы","status":"confirmed","kind":"plan_actual",
"explanation":"В записи назначена одна доза [ID1], а человек сообщает о другой [ID2].",
"sources":[{"id":"ID1","sentences":["ID предложения"]},{"id":"ID2","sentences":["ID предложения"]}],
"excluded":[]},{"group":"другая группа","status":"rejected","reason":"unrelated"}]}.
""" + _TYPES
_BREAK = re.compile(r"(?:[!?;]|(?<!\d)\.|\.(?!\d))[»\"')\]]*\s+|\n+")
_CITATION = re.compile(r"\[([sq][0-9a-f]{14})\]")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Sentence:
    id: str
    start: int
    end: int


def _sentences(signal):
    text = signal.passage.row["text"]
    first, last = max(0, signal.start - _CONTEXT), min(len(text), signal.end + _CONTEXT)
    boundaries = [0, *(match.end() for match in _BREAK.finditer(text)), len(text)]
    for left, right in pairwise(boundaries):
        if right <= first or left >= last:
            continue
        # У беседы без пунктуации включаем ближайшие слова по обе стороны от опорной фразы.
        if right - left > len(signal.quote) + 2 * _CONTEXT:
            if left < first:
                match = _SPACE.search(text, first, min(right, signal.start))
                left = match.end() if match else first
            if right > last:
                spaces = list(_SPACE.finditer(text, max(left, signal.end), last))
                right = spaces[-1].start() if spaces else last
        segment = text[left:right]
        start = left + len(segment) - len(segment.lstrip())
        end = left + len(segment.rstrip())
        if start < end:
            yield Sentence(_id("q", signal.passage.row["fragment_id"], start, end), start, end)


def _verification_source(signal, sentences):
    row = signal.passage.row
    evidence = {"doc": _id("d", row["doc_id"]), "order": row["ordinal"], "type": row["type"],
                "sentences": [{"id": part.id, "text": row["text"][part.start:part.end]} for part in sentences]}
    if not row["text"][:sentences[0].start].strip() and signal.passage.before:
        evidence["before"] = signal.passage.before
    if not row["text"][sentences[-1].end:].strip() and signal.passage.after:
        evidence["after"] = signal.passage.after
    return evidence


def _verify_data(groups, signals, catalog):
    evidence = {}
    candidates = []
    for group in groups:
        dates = [signals[key].passage.row["date"] for key in group.sources if signals[key].passage.row["date"]]
        first = min(dates, default=None)
        days = {}
        for key in group.sources:
            signal = signals[key]
            row = signal.passage.row
            evidence[key] = catalog[key].copy()
            days[key] = (row["date"] - first).days if row["date"] else None
        candidates.append({"id": group.id, "kind": group.kind, "sources": days})
    return {"groups": candidates, "sources": evidence}


def _verification_jobs(groups, signals, catalog):
    width = _VERIFY_CONTEXT - len(_VERIFY) - len(_DATA)
    batch = []
    for group in groups:
        for part in _verification_parts(group, signals, catalog, width):
            if batch and len(_dump(_verify_data([*batch, part], signals, catalog))) > width:
                yield batch
                batch = []
            batch.append(part)
    if batch:
        yield batch


def _verification_parts(group, signals, catalog, width):
    if len(_dump(_verify_data([group], signals, catalog))) <= width:
        yield group
        return

    def chronology(key):
        source = signals[key]
        row = source.passage.row
        return row["date"] is None, row["date"], row["doc_id"], row["ordinal"], source.start

    first, *rest = sorted(group.sources, key=chronology)
    members = [first]
    for key in rest:
        candidate = _group(group.kind, [*members, key])
        if len(members) > 1 and len(_dump(_verify_data([candidate], signals, catalog))) > width:
            yield _group(group.kind, members)
            overlap = _group(group.kind, (first, members[-1], key))
            members = [first, members[-1]] if len(_dump(_verify_data([overlap], signals, catalog))) <= width else [first]
        members.append(key)
    if len(members) > 1:
        yield _group(group.kind, members)


def _evidence(value, group, signals, sentences):
    key = value["id"]
    if key not in group.sources:
        raise ValueError()
    signal = signals[key]
    row = signal.passage.row
    ids = value["sentences"]
    if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
        raise ValueError()
    available = sentences[key]
    chosen = [index for index, sentence in enumerate(available) if sentence.id in ids]
    if len(chosen) != len(ids) or chosen[-1] - chosen[0] + 1 != len(chosen):
        raise ValueError()
    start, end = available[chosen[0]].start, available[chosen[-1]].end
    # Модель может выбрать соседнее предложение того же источника.
    # Не обрезаем ориентир и не подменяем его выбранным предложением.
    anchors = [s for s in available if s.start < signal.end and signal.start < s.end]
    if not anchors:
        raise ValueError()
    start = min(start, anchors[0].start)
    end = max(end, anchors[-1].end)
    return {"fragment_id": row["fragment_id"], "start": row["start"] + start, "end": row["start"] + end}


def _verify(complete, groups, signals, sentences, catalog, *, retry=False):
    data = _verify_data(groups, signals, catalog)
    if retry:
        for key, row in data["sources"].items():
            signal = signals[key]
            row["anchor"] = signal.quote
            row["required"] = [s.id for s in sentences[key] if s.start < signal.end and signal.start < s.end]
    if len(_dump(data)) + len(_VERIFY) + len(_DATA) > _VERIFY_CONTEXT:
        return [], 0, 1
    try:
        instruction = _VERIFY
        if retry:
            instruction += (
                "При повторной проверке используй anchor как ориентир. Для каждого выбранного источника "
                "включи предложения required и процитируй его идентификатор в пояснении в квадратных скобках. "
                "Не выдумывай связь. Если оснований не хватает, верни rejected."
            )
        entries = _request(complete, instruction, data)
    except (GatewayError, ValueError, TypeError) as error:
        if len(groups) > 1 and (not isinstance(error, GatewayError) or error.args == ("invalid_response",)):
            middle = len(groups) // 2
            left = _verify(complete, groups[:middle], signals, sentences, catalog, retry=retry)
            right = _verify(complete, groups[middle:], signals, sentences, catalog, retry=retry)
            return left[0] + right[0], left[1] + right[1], left[2] + right[2]
        return [], 0, 1
    candidates = {group.id: group for group in groups}
    answers, seen, duplicate, discarded = {}, set(), set(), 0
    rejected = set()
    for entry in entries:
        try:
            group = candidates[entry["group"]]
            if group.id in seen:
                duplicate.add(group.id)
                raise ValueError()
            seen.add(group.id)
            if entry["status"] == "rejected" and entry["reason"] in _REJECTIONS:
                rejected.add(group.id)
                continue
            if entry["status"] != "confirmed":
                raise ValueError()
            explanation = entry["explanation"]
            selected = [source["id"] for source in entry["sources"]]
            excluded = entry["excluded"]
            citations = set(_CITATION.findall(explanation))
            referenced = {
                source["id"] for source in entry["sources"]
                if source["id"] in citations or citations.intersection(source["sentences"])
            }
            known = set(selected).union(*(source["sentences"] for source in entry["sources"]))
            if (
                entry["kind"] not in _KINDS or not isinstance(explanation, str)
                or not isinstance(excluded, list) or len(selected) != len(set(selected))
                or len(excluded) != len(set(excluded)) or set(selected) & set(excluded)
                or (set(selected) | set(excluded)) != set(group.sources)
                or not citations <= known or referenced != set(selected)
            ):
                raise ValueError()
            description = re.sub(r"\s+(?=[,.;:!?])", "", _CITATION.sub("", explanation)).strip()
            if not description:
                raise ValueError()
            evidence = [_evidence(value, group, signals, sentences) for value in entry["sources"]]
            unique = {(item["fragment_id"], item["start"], item["end"]): item for item in evidence}
            ordered = sorted(unique)
            if len(ordered) < 2 or any(
                left[0] == right[0] and left[2] > right[1] for left, right in pairwise(ordered)
            ):
                raise ValueError()
            answers[group.id] = {"kind": entry["kind"], "explanation": description,
                                 "sources": list(unique.values())}
        except (ValueError, KeyError, TypeError):
            discarded += 1
    valid = [result for key, result in answers.items() if key not in duplicate]
    unresolved = (candidates.keys() - rejected - answers.keys()) | duplicate
    if unresolved and not retry:
        errors = 0
        dropped = max(0, discarded + len(candidates.keys() - seen) - len(unresolved))
        for key in sorted(unresolved):
            recovered, invalid, failed = _verify(complete, [candidates[key]], signals, sentences, catalog, retry=True)
            valid.extend(recovered)
            dropped += invalid
            errors += failed
        return valid, dropped, errors
    return valid, discarded + len(candidates.keys() - seen), 0
