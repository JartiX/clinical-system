"""Локальное распознавание имён, мест и организаций в русских текстах."""

import csv

from natasha import Doc, NewsEmbedding, NewsNERTagger, Segmenter
from presidio_analyzer import (
    AnalyzerEngine,
    EntityRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NoOpNlpEngine

from ..config import settings
from ..morphology import analyzer

_TYPES = {"PER": "PERSON", "LOC": "LOCATION", "ORG": "ORGANIZATION"}


class RussianRecognizer(EntityRecognizer):
    def __init__(self):
        super().__init__(supported_entities=list(_TYPES.values()), supported_language="ru")

    def load(self):
        self.segmenter = Segmenter()
        self.tagger = NewsNERTagger(NewsEmbedding())

    def analyze(self, text, entities, nlp_artifacts=None):
        document = Doc(text)
        document.segment(self.segmenter)
        document.tag_ner(self.tagger)
        return [
            RecognizerResult(_TYPES[span.type], span.start, span.stop, 1.0)
            for span in document.spans
            if _TYPES.get(span.type) in entities
        ]


def build_recognizer():
    # Без стандартного движка Presidio, который может загружать языковые модели.
    engine = AnalyzerEngine(
        registry=RecognizerRegistry(recognizers=[RussianRecognizer()], supported_languages=["ru"]),
        supported_languages=["ru"],
        nlp_engine=NoOpNlpEngine([{"lang_code": "ru", "model_name": ""}]),
    )
    headers = set()
    content = settings.content_dir
    for filename, field in (
        ("instrument_items.csv", "text"),
        ("table_columns.csv", "header"),
        ("demonstration_items.csv", "header"),
    ):
        with (content / filename).open(encoding="utf-8-sig", newline="") as file:
            headers.update(row[field].strip() for row in csv.DictReader(file))

    with (content / "answer_scales.csv").open(encoding="utf-8-sig", newline="") as file:
        answers = {row["label"].casefold() for row in csv.DictReader(file)}
    with (content / "clinical_terms.csv").open(encoding="utf-8-sig", newline="") as file:
        names = {row["label"].casefold() for row in csv.DictReader(file) if row["fact_type"] == "medication"}

    def probable_identifier(token):
        # Отдельные названия лекарств, ответы и глаголы в начале реплики дают ложные совпадения.
        # Словарь, введённый проверяющим, и отдельные правила маскировки действуют всегда.
        if token.casefold() in names | answers:
            return False
        if token.isalpha():
            parsed = analyzer().parse(token)
            if parsed and parsed[0].is_known and parsed[0].tag.POS in {"VERB", "INFN"}:
                return False
        return True

    def recognize(value, *, header=False):
        # Исключение действует только для полной утверждённой подписи колонки.
        if not value.strip() or (header and value.strip() in headers):
            return []
        results = engine.analyze(text=value, language="ru")
        found = [value[hit.start : hit.end] for hit in results]
        return [word for word in found if probable_identifier(word)]

    return recognize
