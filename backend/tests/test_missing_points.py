"""Проверка предложений модели на синтетических текстовых слоях."""

import pytest

from app.hypotheses.missing_points import validate_additions

TEXT = "Пациентам не рекомендуется менять режим контроля через 12 дней [7]."
OTHER = "Рекомендуется записывать показания прибора два раза в день."
GRADE = "Уровень убедительности рекомендации – В (уровень достоверности\nдоказательств – 3)."
NOTE = "Уточнить время записи и порядок проверки."
POINT = {"text": TEXT, "comment": NOTE, "section_no": "2.3", "section": "Проверка", "uur": "B", "udd": 3}
LAYER = f"2.3. Проверка\n• {TEXT}\n{GRADE}\nКомментарий: {NOTE}"
EMPTY = {"items": []}


def test_confirm_exact_point_and_neighbouring_fields():
    layer = LAYER.replace("контроля через", "контро\u00ad\r\nля\u00a0  через").replace("не ", "не\n")
    assert validate_additions([{**POINT, "id": "K001", "page": 6}], layer, EMPTY) == ([POINT], 0)


def test_line_wrap_and_ligatures():
    text = "Рекомендуется проверить исходный файл office у врача-терапевта."
    layer = text.replace("office", "oﬃce").replace("врача-", "врача-\n")
    (result,), rejected = validate_additions([{"text": text}], layer, EMPTY)
    assert not rejected and result["text"] == text


@pytest.mark.parametrize("text", [
    TEXT.replace("не ", ""), TEXT.replace("12", "21"), TEXT.replace("дней", "часов"),
    TEXT.replace("12", "1²"), TEXT.split(" через")[0], TEXT.split(" [")[0] + ".",
    TEXT.replace("12", "1 2"), TEXT.replace("Пациентам ", ""), TEXT.lower(),
])
def test_fabricated_or_incomplete_text(text):
    assert validate_additions([{"text": text}], LAYER, EMPTY) == ([], 1)


@pytest.mark.parametrize("prefix", ["Не\n", "Не ", "При наличии исключений\n", "Комментарий: ", "10"])
def test_cannot_drop_prefix(prefix):
    assert validate_additions([{"text": OTHER}], prefix + OTHER, EMPTY) == ([], 1)


def test_cannot_truncate_or_join_points():
    assert validate_additions([{"text": OTHER}], OTHER + "\nТолько при согласовании.", EMPTY) == ([], 1)
    assert validate_additions([{"text": OTHER + " • " + TEXT}], f"{OTHER}\n• {TEXT}", EMPTY) == ([], 1)
    assert validate_additions([{"text": "Рекомендуется запись."}], "Рекомендуется запись.", EMPTY) == ([], 1)


def test_dosage_is_not_a_heading_and_short_comment_is_not_a_quote():
    text = "Рекомендуется проводить контроль в течение 12 ч."
    for suffix in (" 2 раза в сутки.", "\n2 раза в сутки."):
        assert validate_additions([{"text": text}], text + suffix, EMPTY) == ([], 1)
    layer = LAYER.replace(NOTE, "Срок контроля 12 дней.")
    (result,), _ = validate_additions([{**POINT, "comment": "Срок контроля 1"}], layer, EMPTY)
    assert result["comment"] == "" and result["incomplete_comment"]


def test_attributes_must_belong_to_this_point():
    layer = (
        f"2.2 Осмотр\n• {TEXT}\nУУР A, УДД 1.\nКомментарий: {NOTE} Не пропускать этап.\n"
        f"2.3. Проверка\n• {OTHER}\n{GRADE}\nКомментарий: {NOTE}"
    )
    assert validate_additions([POINT], layer, EMPTY) == (
        [{"text": TEXT, "comment": "", "section_no": None, "section": None, "uur": None, "udd": None,
          "incomplete_comment": True}], 0,
    )


def test_ambiguous_evidence_grade_needs_expert():
    layer = LAYER.replace("доказательств", "рекомендации")
    assert validate_additions([POINT], layer, EMPTY) == ([{**POINT, "udd": None}], 0)


def test_invalid_types_do_not_create_fields():
    raw = [None, 42, [], {}, {"text": []}, {**POINT, "udd": True, "comment": 1, "section": ["Проверка"]}]
    (result,), rejected = validate_additions(raw, LAYER.replace("– 3", "– 1"), EMPTY)
    assert rejected == 5
    assert result == {**POINT, "udd": None, "comment": "", "section": None, "section_no": None,
                      "incomplete_comment": True}


def test_duplicate_in_any_edition_item_or_same_reply():
    existing = {"items": [{"page": 99, "text": "• " + TEXT.lower().split("[")[0]}]}
    assert validate_additions([POINT], LAYER, existing) == ([], 1)
    assert validate_additions([POINT, POINT], LAYER, EMPTY) == ([POINT], 1)
    assert validate_additions([POINT], LAYER + "\n" + LAYER, EMPTY) == ([], 1)


def test_page_limit_and_missing_layer():
    raw = [{"text": f"Рекомендуется записать результат этапа {n} в отдельный журнал."} for n in range(10)]
    layer = "\n".join("• " + row["text"] for row in raw)
    accepted, rejected = validate_additions(raw, layer, EMPTY)
    assert len(accepted) == 8 and rejected == 2
    assert validate_additions(raw, "", EMPTY) == ([], 10)


@pytest.mark.parametrize("split", ["не|рекомендуется", "не рекоменд\u00ad|уется"])
@pytest.mark.parametrize("template", ["{body}\n{page}", "{page}\n{body}"])
def test_point_across_pages_keeps_negation_and_metadata(split, template):
    left, right = LAYER.replace("не рекомендуется", split).split("|")
    layer = template.format(body=left, page=14)
    following = template.format(body=f"{right}\n• {OTHER}", page=15)
    raw = [POINT, POINT, {"text": TEXT.replace("не ", "")}, {"text": OTHER}]
    assert validate_additions(raw, layer, EMPTY, next_layer=following, page=14) == (
        [{**POINT, "spans_pages": True}], 3,
    )
    assert validate_additions([POINT], layer, {"items": [POINT]}, next_layer=following, page=14) == ([], 1)


def test_hyphen_at_page_break_is_preserved():
    left = "• Рекомендуется уточнить время записи у врача-"
    text = left[2:] + "терапевта."
    (result,), rejected = validate_additions(
        [{"text": text}, {"text": text.replace("-", "")}], left, EMPTY, next_layer="терапевта.", page=2,
    )
    assert rejected == 1 and result["text"] == text and result["spans_pages"]


@pytest.mark.parametrize("suffix", [GRADE, "доказательств", "Комментарий:", "и порядок проверки."])
def test_grades_and_full_comment_can_continue_on_next_page(suffix):
    left, _, right = LAYER.partition(suffix)
    assert validate_additions([POINT], left, EMPTY, page=8, next_layer=suffix + right) == (
        [{**POINT, "spans_pages": True}], 0,
    )


@pytest.mark.parametrize("comment", ["", "Уточнить время записи", "Иной текст."])
def test_comment_fragment_requires_review(comment):
    left, right = LAYER.split(" и порядок")
    raw = [{**POINT, "comment": comment}]
    assert validate_additions(raw, left, EMPTY, page=8, next_layer="и порядок" + right) == (
        [{**POINT, "comment": "", "incomplete_comment": True, "spans_pages": True}], 0,
    )


def test_no_comment_does_not_require_comment_review():
    left = LAYER.split("Комментарий:")[0]
    assert validate_additions([POINT], left, EMPTY, page=8, next_layer="• " + OTHER) == (
        [{**POINT, "comment": ""}], 0,
    )


def test_top_fragment_is_not_a_new_point():
    assert validate_additions([POINT], "2\n" + TEXT, EMPTY, page=2) == ([], 1)
    assert validate_additions([POINT], LAYER, EMPTY, page=2, next_layer=OTHER) == ([POINT], 0)
    assert validate_additions([{"text": OTHER + " " + TEXT}], "• " + OTHER, EMPTY, next_layer=TEXT) == ([], 1)


def test_cannot_skip_continuation_or_page_boundary_number():
    left, right = LAYER.split(" через ")
    for following in ("через 12 дней [7].\nТолько при согласовании.", "99\nчерез " + right):
        assert validate_additions([POINT], left, EMPTY, page=14, next_layer=following) == ([], 1)
    assert validate_additions([POINT], left + "\n14", EMPTY, page=14, next_layer="через " + right) == ([], 1)
    text = "Рекомендуется проводить контроль в течение 12 ч."
    assert validate_additions([{"text": text}], "• " + text, EMPTY, next_layer="2 раза в сутки.") == ([], 1)
