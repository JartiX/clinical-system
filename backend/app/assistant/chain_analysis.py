"""Поиск связей по карте с независимой проверкой дословных оснований."""

import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations

from ..extraction.windows import windows
from ..model_gateway import GatewayError
from .chain_protocol import (
    _CONTEXT,
    _DATA,
    _FACT_FIELDS,
    _KINDS,
    _TYPES,
    _batches,
    _dump,
    _group,
    _id,
    _request,
)
from .chain_verification import (
    _sentences,
    _verification_jobs,
    _verification_source,
    _verify,
)

_READ_CONTEXT = 16000
_MAP_CONTEXT = 48000
_SIGNALS = _KINDS | {"topic"}
_READ = """Чтение фрагментов
Прочитай весь текст каждого переданного отрывка и извлеки компактные ориентиры для сверки
с остальной картой, даже когда извлечённых фактов нет. Факты служат подсказкой, основание — текст.
Отметь отсылки (например, «его отменили», «как в прошлый раз»), изменения, расхождения, назначения
и действия. Сохраняй также опорные утверждения (topic), к которым ещё могут ссылаться другие записи.
Включай в дословный ориентир предмет и утверждение с существенными условиями и отрицанием,
избегай одиночных общих слов. Используй идентификатор отрывка и цитату только из его поля text.
Поля before и after дают соседний контекст. Не повторяй одно утверждение без нового основания.
Верни только JSON {"links":[{"id":"идентификатор отрывка","quote":"дословная фраза","signal":"topic"}]}.
""" + _TYPES
_MAP = """Подбор групп
Сопоставь ориентиры всей представленной части карты, в том числе из отдалённых документов,
с разными формулировками. day — относительный день документа, а не дата события внутри рассказа.
Для каждой содержательной связи собери все её звенья. В одной группе могут быть два и более
ориентира, например назначение, рассказ о приёме и последующее изменение. Не дроби одно наблюдение
на пары только из-за длины цепочки. Не объединяй группы по одному лишь общему слову, препарату,
диагнозу или близости дат. Разные моменты времени сами по себе не противоречат друг другу.
Верни только JSON {"links":[{"kind":"plan_actual","sources":["идентификатор ориентира","другой идентификатор"]}]}.
Нет связи — {"links":[]}.
""" + _TYPES


@dataclass(frozen=True)
class Passage:
    id: str
    row: dict
    start: int
    cursor: int
    end: int
    before: str
    after: str

    @property
    def text(self):
        return self.row["text"][self.start:self.end]


@dataclass(frozen=True)
class Signal:
    id: str
    passage: Passage
    start: int
    end: int
    kind: str

    @property
    def quote(self):
        return self.passage.row["text"][self.start:self.end]


def _position(text, quote):
    if not isinstance(quote, str) or not quote.strip() or quote != quote.strip() or "■" in quote:
        raise ValueError()
    start = text.find(quote)
    if start < 0 or start != text.rfind(quote):
        raise ValueError()
    end = start + len(quote)
    if (start and text[start - 1].isalnum() and quote[0].isalnum()) or (
        end < len(text) and text[end].isalnum() and quote[-1].isalnum()
    ):
        raise ValueError()
    return start, end


def _facts(row):
    values = {
        _dump({key: fact[key] for key in _FACT_FIELDS if key in fact and fact[key] is not None})
        for fact in row.get("facts", ())
    }
    return [json.loads(value) for value in sorted(values - {"{}"})]


def _neighbor(row, other, step):
    if other is None or other["ordinal"] != row["ordinal"] + step:
        return ""
    return other["text"][-_CONTEXT:] if step < 0 else other["text"][:_CONTEXT]


def _read_jobs(rows):
    documents = defaultdict(list)
    for row in rows:
        documents[row["doc_id"]].append(row)
    for key in sorted(documents):
        document = sorted(documents[key], key=lambda row: (row["ordinal"], row["start"], row["fragment_id"]))
        items = []
        width = _READ_CONTEXT - len(_READ) - len(_DATA) - 2
        # Контекст соседних записей добавляем только на стыках запросов.
        width -= 2 * len(_dump({"before": "\\" * _CONTEXT}))
        for index, row in enumerate(document):
            before = _neighbor(row, document[index - 1] if index else None, -1)
            after = _neighbor(row, document[index + 1] if index + 1 < len(document) else None, 1)
            for window in windows(row["text"]):
                key = _id("f", row["fragment_id"], window.start, window.end)
                passage = Passage(key, row, window.start, window.cursor, window.end, before, after)
                facts = _facts(row) if not window.cursor else []
                data = {"id": key, "type": row["type"], "text": passage.text}
                # Большой перечень извлечённых фактов не вытесняет текст из контекста.
                fact_width = width - len(_dump(data)) - 40
                for values in _batches(facts, fact_width, lambda value: len(_dump(value))):
                    if len(_dump({**data, "facts": values})) <= width:
                        items.append((passage, {**data, "facts": values}))
                if not items or items[-1][0] != passage:
                    items.append((passage, data))
        for batch in _batches(items, width, lambda item: len(_dump(item[1]))):
            first, last = batch[0][0], batch[-1][0]
            if not first.start and first.before:
                batch[0][1]["before"] = first.before
            if last.end == len(last.row["text"]) and last.after:
                batch[-1][1]["after"] = last.after
            yield batch


def _read(complete, job):
    passages = {passage.id: passage for passage, _ in job}
    try:
        entries = _request(complete, _READ, [data for _, data in job])
    except (GatewayError, ValueError, TypeError) as error:
        if len(job) > 1 and (not isinstance(error, GatewayError) or error.args == ("invalid_response",)):
            middle = len(job) // 2
            left = _read(complete, job[:middle])
            right = _read(complete, job[middle:])
            return left[0] + right[0], left[1] | right[1], left[2] + right[2], left[3] + right[3]
        return [], set(passages), 0, 1
    signals, discarded = [], 0
    for entry in entries:
        try:
            passage = passages[entry["id"]]
            kind = entry["signal"]
            if kind not in _SIGNALS:
                raise ValueError()
            start, end = _position(passage.text, entry["quote"])
            start, end = passage.start + start, passage.start + end
            if end <= passage.cursor:
                continue
            key = _id("s", passage.row["fragment_id"], start, end, kind)
            signals.append(Signal(key, passage, start, end, kind))
        except (ValueError, KeyError, TypeError):
            discarded += 1
    return signals, set(), discarded, 0


def _map_jobs(signals):
    dates = [signal.passage.row["date"] for signal in signals.values() if signal.passage.row["date"]]
    first = min(dates, default=None)
    data = [
        {
            "id": signal.id, "doc": _id("d", signal.passage.row["doc_id"]),
            "order": signal.passage.row["ordinal"], "type": signal.passage.row["type"],
            "day": (signal.passage.row["date"] - first).days if signal.passage.row["date"] else None,
            "quote": signal.quote, "signal": signal.kind,
        }
        for signal in signals.values()
    ]
    width = _MAP_CONTEXT - len(_MAP) - len(_DATA) - 2
    if len(_dump(data)) <= width:
        yield data
        return
    pages = list(_batches(data, width // 2, lambda item: len(_dump(item))))
    # Каждая пара страниц имеет общую сверку, в том числе если документы далеки по времени.
    for first_page, second_page in combinations(pages, 2):
        yield first_page + second_page


def _map(complete, data):
    try:
        entries = _request(complete, _MAP, data)
    except (GatewayError, ValueError, TypeError):
        return [], 0, 1
    allowed = {item["id"] for item in data}
    groups, discarded = [], 0
    for entry in entries:
        try:
            ids = entry["sources"]
            if (
                entry["kind"] not in _KINDS or not isinstance(ids, list)
                or len(set(ids)) < 2 or not set(ids) <= allowed
            ):
                raise ValueError()
            groups.append(_group(entry["kind"], ids))
        except (ValueError, KeyError, TypeError):
            discarded += 1
    return groups, discarded, 0


def _joined_groups(groups_by_page):
    """Общие ориентиры позволяют проверить цепочку, когда она разложилась по страницам."""
    grouped = defaultdict(list)
    for group, pages in groups_by_page.values():
        grouped[group.kind].append((group, pages))
    for kind, members in grouped.items():
        components = {}
        for group, pages in members:
            found = {id(components[key]): components[key] for key in group.sources if key in components}
            sources = set(group.sources)
            map_pages = set(pages)
            max_size = len(sources)
            for other_sources, other_pages, other_size in found.values():
                sources.update(other_sources)
                map_pages.update(other_pages)
                max_size = max(max_size, other_size)
            component = sources, map_pages, max_size
            for source in sorted(sources):
                components[source] = component
        unique = {id(component): component for component in components.values()}
        for sources, pages, max_size in sorted(unique.values(), key=lambda entry: sorted(entry[0])):
            if len(pages) > 1 and len(sources) > max_size:
                yield _group(kind, sources)


def analyze(rows, complete, *, workers=1):
    """Получает только проверенные позиции. Параллельный режим требует потокобезопасного complete."""
    jobs = list(_read_jobs(rows))
    if workers == 1:
        return _analyze(jobs, complete, map)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return _analyze(jobs, complete, pool.map)


def _analyze(jobs, complete, run):
    passages = {passage.id: passage for job in jobs for passage, _ in job}
    signals, failed, discarded, failed_batches = {}, set(), 0, 0
    for found, missed, invalid, errors in run(lambda job: _read(complete, job), jobs):
        signals.update((signal.id, signal) for signal in found)
        failed.update(passages[key].row["fragment_id"] for key in missed)
        discarded += invalid
        failed_batches += errors
    groups_by_page = {}
    if len(signals) >= 2:
        for page, (found, invalid, errors) in enumerate(run(lambda data: _map(complete, data), _map_jobs(signals))):
            for group in found:
                groups_by_page.setdefault(group.id, (group, set()))[1].add(page)
            discarded += invalid
            failed_batches += errors
    groups = {key: group for key, (group, _) in groups_by_page.items()}
    for group in _joined_groups(groups_by_page):
        groups.setdefault(group.id, group)
    links = {}
    source_ids = {key for group in groups.values() for key in group.sources}
    sentences = {key: tuple(_sentences(signals[key])) for key in source_ids}
    catalog = {key: _verification_source(signals[key], parts) for key, parts in sentences.items()}
    jobs = _verification_jobs(groups.values(), signals, catalog)
    for found, invalid, errors in run(lambda job: _verify(complete, job, signals, sentences, catalog), jobs):
        for link in found:
            sources = [(item["fragment_id"], item["start"], item["end"]) for item in link["sources"]]
            links.setdefault((link["kind"], tuple(sorted(sources))), link)
        discarded += invalid
        failed_batches += errors
    processed = {passage.row["fragment_id"] for passage in passages.values()} - failed
    return {"links": list(links.values()), "processed": processed, "discarded": discarded,
            "failed_batches": failed_batches}
