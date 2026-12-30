"""Локальная проверка исходящего текста на вымышленных документах."""

from types import SimpleNamespace

import pytest

from app.deidentification.masking import redact
from app.extraction import model
from app.model_gateway import GatewayError
from app.model_privacy import require_safe_text, screened_synthetic_text


@pytest.mark.parametrize(
    "number",
    ["555-12-34", "Тел: 5551234", "Тел. 555 12 34", "+7 (999) 555‑12‑34"],
)
def test_local_numbers_removed_in_full(number):
    with pytest.raises(GatewayError, match="^privacy$"):
        require_safe_text(number)
    assert redact(number, [], 0) == "[скрыто]"


def test_number_does_not_consume_clinical_data():
    clinical = "2024-12-02 АД 120 80 70"
    assert redact("Телефон 555-12-34 " + clinical, [], 1) == "[скрыто] 2024-12-03 АД 120 80 70"
    for line in (clinical, "01.03.2025 Приём повторный", "100 мг сертралина"):
        masked, _ = screened_synthetic_text("Телефон 555-12-34\n" + line, "DEMO", [])
        assert masked.endswith("\n" + line) and "555" not in masked


@pytest.mark.parametrize(
    "private",
    [
        "Телефон 555-12-34",
        "Место работы: Пример",
        "Номер полиса 123 123",
        "Документ 698da0c0-78ca-4aac-97dc-fcbbd339d85c",
        "Карта № 123456",
        "Пациент: Я принимаю таблетки. TEST_ALIAS",
    ],
)
def test_synthetic_extraction_sends_only_safe_lines(monkeypatch, private):
    before = "Пациент: Я принимаю таблетки.\n"
    after = "\nКалий 4.1\nАЛТ 33\nПациентка: С утра тошнота."
    patient = SimpleNamespace(code="DEMO", aliases=["test_alias"])
    doc = SimpleNamespace(
        data_class="synthetic", patient=patient, text=before + private + after
    )
    gateway = SimpleNamespace(data_class="synthetic", calls=[])
    sent = []

    def capture(doc, text, gateway, **kwargs):
        sent.append(text)
        gateway.calls.append({})
        return []

    monkeypatch.setattr(model, "request_extractions", capture)
    model.model_candidates(doc, gateway, [])
    assert sent == [before + "■" * len(private) + after]
    assert gateway.calls == [{"masked": True}]
    assert screened_synthetic_text(doc.text, patient.code, patient.aliases)[1] == [
        (len(before), len(before) + len(private))
    ]


@pytest.mark.parametrize(
    "private",
    [
        "Телефон:\xa0\n5551234",
        "Телефон: 555\n1234",
        "Место работы:\nПример",
        "Карта № 123456\u200b",
        "Карта № 123456 token: fake-value",
    ],
)
def test_uncertain_boundaries_or_forbidden_content_block_document(private):
    with pytest.raises(GatewayError, match="^privacy$") as caught:
        screened_synthetic_text(private + "\nСон нарушен.", "DEMO", [])
    assert caught.value.__context__ is None
