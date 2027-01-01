"""Проверка состава запроса и изоляции журналов без обращения к модели."""

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from absl import logging as absl_logging

from app.extraction import model_request as request
from app.extraction.catalog import Term
from app.extraction.model_prompt import prompt_description
from app.model_gateway import GatewayError


@pytest.mark.parametrize("kind,source", [
    ("interview_transcript", "беседа"),
    ("informant_interview", "беседа с информантом"),
    ("informant_record", "сведения информанта"),
    ("progress_note", "клиническая запись"),
])
def test_focus_does_not_change_instruction_or_catalog(kind, source):
    catalog = "event: пример\nsymptom: тест"
    ending = f"Вид документа — {source}.\n{catalog}"
    plain = prompt_description(kind, None, catalog)
    assert plain.endswith("пустые значения. " + ending)
    expected = (
        plain.removesuffix(ending)
        + "Врач выбрал в последнем отрывке символы с 3 по 9 включительно. "
        "Разбери утверждения именно в этом месте. Остальные реплики используй для контекста. "
        "Цитируй целое утверждение даже при выборе одного слова. "
        + ending
    )
    assert prompt_description(kind, (2, 9), catalog).encode() == expected.encode()


def test_catalog_visibility_limit_aliases_and_private_entries(monkeypatch):
    patient = SimpleNamespace(code="DEMO-CHECK", aliases=("СКРЫТАЯФРАЗА",))
    folded = "особая фраза и пример"
    base = Term("event", None, "Исходное", original_label="Исходное")
    match = Term(
        "symptom", None, "Новое", re.compile("особая фраза"), extension=True,
        aliases=("другое", "особая фраза", "пример"),
    )
    private = Term("event", None, "СКРЫТАЯФРАЗА", original_label="Прежнее")
    extra = [
        Term("symptom", None, f"Другое {i:02}", re.compile("отсутствует"), extension=True)
        for i in reversed(range(31))
    ]
    relevant = Term("event", None, "Пример", re.compile("нет"), extension=True)
    monkeypatch.setattr(request, "terms", lambda: [base, *extra, match, private, relevant])
    selected = request._visible_terms(folded, set(folded.split()))
    assert selected == [base, match, private, relevant, *list(reversed(extra))[:29]]
    assert request._safe_catalog(selected[:4], folded, patient).splitlines() == [
        "event: Исходное", "symptom: Новое (в тексте: особая фраза, пример)", "event: Пример",
    ]


def test_examples_exclude_known_new_terms_and_preserve_order_on_ties(monkeypatch):
    def example(text, new_term=None):
        attrs = {"new_term": new_term} if new_term else None
        return SimpleNamespace(text=text, extractions=[SimpleNamespace(attributes=attrs)])

    known = example("Совпадение", "известное")
    new = example("Новое", "новое")
    closer = example("Совпадение")
    others = [example(f"Образец {i}") for i in range(19)]
    examples = [known, *others, closer, new]
    monkeypatch.setattr(request, "load_examples", lambda: examples)
    monkeypatch.setattr(request, "_matches", lambda text: text == "известное")
    assert request._nearby_examples({"совпадение"}) == [new, closer, *others[:18]]
    examples.pop(1)
    assert request._nearby_examples({"совпадение"}) == [*others[1:], closer, new]


def test_simultaneous_requests_filter_only_own_threads_and_restore_loggers(monkeypatch):
    loggers = (absl_logging.get_absl_logger(), logging.getLogger("langextract.debug"))
    original = [tuple(logger.filters) for logger in loggers]
    entered = Barrier(3, timeout=10)
    release = Event()

    def visible():
        return [bool(logger.filter(logging.makeLogRecord({"msg": "Пример"}))) for logger in loggers]

    def annotate(text, *args, **kwargs):
        entered.wait()
        if text == "сбой":
            raise ValueError("Фрагмент не должен попадать в ошибку")
        if not release.wait(10):
            raise TimeoutError
        return SimpleNamespace(extractions=visible())

    monkeypatch.setattr(request, "_annotate", annotate)
    doc = SimpleNamespace(doc_type="progress_note")
    with ThreadPoolExecutor(max_workers=2) as pool:
        success, failure = [pool.submit(request.request_extractions, doc, text, None) for text in ("данные", "сбой")]
        try:
            entered.wait()
            with pytest.raises(GatewayError, match="^invalid_response$"):
                failure.result(timeout=10)
            assert visible() == [True, True]
        finally:
            release.set()
        assert success.result(timeout=10) == [False, False]
    assert [tuple(logger.filters) for logger in loggers] == original
