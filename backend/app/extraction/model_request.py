"""Подготовка контекста и единственный запрос LangExtract через проверенный шлюз."""

import json
import re
from functools import lru_cache
from logging import getLogger
from threading import get_ident

from ..config import settings
from ..model_gateway import Gateway, GatewayError
from ..model_privacy import require_safe_text
from .catalog import Term, terms
from .model_prompt import prompt_description
from .term_matching import _fold, _matches
from .windows import SIZE


@lru_cache
def load_examples():
    from langextract.core import data

    path = settings.content_dir / "extraction_examples.json"
    examples = json.loads(path.read_text(encoding="utf-8"))
    return [
        data.ExampleData(
            text=e["text"],
            extractions=[
                data.Extraction(
                    extraction_class=x["type"],
                    extraction_text=x["quote"],
                    attributes=x["attributes"],
                )
                for x in e["extractions"]
            ],
        )
        for e in examples
    ]


def _visible_terms(folded: str, vocabulary: set[str]) -> list[Term]:
    """После базовых и упомянутых понятий добавляем до 30 близких дополнений."""
    available = terms()
    visible = [term for term in available if not term.extension or term.pattern.search(folded)]
    extensions = [term for term in available if term.extension and term not in visible]
    extensions.sort(
        key=lambda term: (
            -len(vocabulary.intersection(re.findall(r"\w+", _fold(term.label)))),
            term.fact_type,
            term.label,
        )
    )
    return [*visible, *extensions[:30]]


def _safe_catalog(candidates: list[Term], folded: str, patient) -> str:
    """Сверяем изменённые названия и видимые синонимы с ограничениями текущей карты."""
    entries = []
    for term in candidates:
        aliases = [alias for alias in term.aliases if _fold(alias) in folded]
        if term.extension or term.label != term.original_label or aliases:
            try:
                require_safe_text(
                    term.label,
                    *aliases,
                    patient_code=getattr(patient, "code", None),
                    aliases=getattr(patient, "aliases", None) or (),
                )
            except GatewayError:
                # Сомнительная запись старого справочника не должна передаваться
                # в модель или прерывать работу с остальными понятиями.
                continue
        hint = " (в тексте: " + ", ".join(aliases) + ")" if aliases else ""
        entries.append(f"{term.fact_type}: {term.label}{hint}")
    return "\n".join(entries)


def _nearby_examples(vocab: set[str]):
    # Отбираем близкие примеры, оставляя место новым формулировкам. Сам текст карты
    # в справочник и примеры не попадает.
    examples = [
        e
        for e in load_examples()
        if not any(
            (x.attributes or {}).get("new_term") and _matches(_fold(x.attributes["new_term"]))
            for x in e.extractions
        )
    ]
    if len(examples) <= 20:
        return examples

    def relevance(example):
        words = set(re.findall(r"\w+", _fold(example.text)))
        new = any((x.attributes or {}).get("new_term") for x in example.extractions)
        return new, len(words & vocab)

    return sorted(examples, key=relevance, reverse=True)[:20]


def _annotate(text, doc_type, gateway: Gateway, *, selection=None, patient=None):
    import langextract as lx
    from langextract.core import base_model, types

    class Proxy(base_model.BaseLanguageModel):
        def infer(self, batch_prompts, **kwargs):
            for prompt in batch_prompts:
                yield [types.ScoredOutput(score=1.0, output=gateway.complete(prompt))]

    folded = _fold(text)
    vocabulary = set(re.findall(r"\w+", folded))
    catalog = _safe_catalog(_visible_terms(folded, vocabulary), folded, patient)
    examples = _nearby_examples(vocabulary)
    return lx.extract(
        text,
        model=Proxy(),
        examples=examples,
        use_schema_constraints=False,
        fetch_urls=False,
        fence_output=False,
        max_char_buffer=SIZE,
        batch_length=1,
        max_workers=1,
        show_progress=False,
        resolver_params={
            "enable_fuzzy_alignment": False,
            "suppress_parse_errors": False,
        },
        prompt_description=prompt_description(doc_type, selection, catalog),
    )


def request_extractions(doc, text: str, gateway: Gateway, *, selection=None):
    from absl import logging

    # В отладочном режиме библиотека записывает запрос и ответ целиком.
    # Фильтр касается только текущего потока на время однопоточного извлечения.
    loggers = (logging.get_absl_logger(), getLogger("langextract.debug"))
    thread = get_ident()

    def other_thread(record):
        return record.thread != thread

    for logger in loggers:
        logger.addFilter(other_thread)
    try:
        result = _annotate(
            text, doc.doc_type, gateway, selection=selection, patient=getattr(doc, "patient", None)
        )
    except GatewayError:
        raise
    except Exception:  # noqa: BLE001 — граница сторонней библиотеки
        # Ошибки разбора провайдера могут содержать исходный текст.
        raise GatewayError("invalid_response") from None
    finally:
        for logger in loggers:
            logger.removeFilter(other_thread)
    return result.extractions or []
