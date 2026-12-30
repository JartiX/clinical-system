"""Контроль повреждённых обозначений по единственной проверяемой цитате."""

import json
from types import SimpleNamespace

from app.hypotheses import checks
from app.hypotheses.proofreading import Passage, build_prompt, validate_reply
from app.hypotheses.recognition import focus_quotes, visual_change


def _reply(item, pairs):
    return validate_reply(
        json.dumps(
            {
                "items": [{"id": item.id, "visible": True}],
                "suggestions": [
                    {"id": item.id, "field": "text", "before": old, "after": new} for old, new in pairs
                ],
                "needs_review": False,
            }
        ),
        [item],
    )


def test_prompt_only_points_at_exact_source_and_never_guesses_a_replacement():
    item = Passage(
        id="K031",
        section="Тема",
        text="Первый пример (а§б) из текста; второй пример (В1г) для проверки. Уровень другой шкалы (12-14).",
        comment="Уровень другой шкалы (1244) указан отдельно.",
    )
    prompt = build_prompt([item])
    assert "Опоры для сверки" in prompt
    hints = list(focus_quotes(item))
    for field in ("text", "comment"):
        source = getattr(item, field)
        end = 0
        for cue in [row["before"] for row in hints if row["field"] == field]:
            assert source.count(cue) == 1 and source.index(cue) >= end and len(cue) <= 240
            end = source.index(cue) + len(cue)
    assert any("1244" in row["before"] for row in hints)
    assert any("12-14" in row["before"] for row in hints)
    assert json.loads(prompt.splitlines()[-1])[0]["comment"] == item.comment


def test_shared_unchanged_context_is_safe_to_separate_but_changed_context_is_not():
    old1 = "Сначала проверяют искажённое слово (1§М) в источнике"
    old2 = "источнике и следующее слово (1§Н) из того же файла"
    item = Passage(id="K001", section="Раздел", text=old1 + old2[len("источнике") :], comment="")
    new1, new2 = old1.replace("1§М", "XYZ"), old2.replace("1§Н", "ABC")
    result = _reply(item, [(old2, new2), (old1, new1)])
    second, first = result["suggestions"]
    assert not result["discarded"] and "review_suggestions" not in result
    assert (
        first["end"] == second["start"]
        and first["after"] + second["after"] == new1 + new2[len("источнике") :]
    )
    conflict = _reply(item, [(old1, new1.replace("источнике", "тексте")), (old2, new2)])
    assert conflict["discarded"] == 2 and not conflict["suggestions"]


def test_damaged_identifier_requires_context_and_cannot_change_independent_numbers():
    old = "Проверка (1§М) в строке 10 (Нитап тти по бе Б а е п с у У1гиз Н1У 1) по источнику."
    new = "Проверка (IgM) в строке 10 (Human immunodeficiency virus HIV 1) по источнику."
    assert not visual_change(old, new)
    old, new = "Оценка обозначений: " + old, "Оценка обозначений: " + new
    assert visual_change(old, new)
    assert not visual_change(old, new.replace("строке 10", "строке 11"))
    assert not visual_change(old, new.replace("HIV 1", "HIV 2"))
    assert not visual_change(old, new.replace("строке", "другом месте"))
    item = Passage(id="K001", section="Раздел", text=old, comment="")
    (proposal,) = _reply(item, [(old, new)])["suggestions"]
    assert proposal["visual"] and proposal["before"] == old


def test_parser_signal_returns_if_any_required_suggestion_is_rejected():
    left = "Первое чтение (1§М) проверено."
    right = "Второе чтение (1§Н) проверено."
    item = Passage(id="K001", section="Тема", text=left + " " + right, comment="")
    changes = _reply(item, [(left, left.replace("1§М", "XYZ")), (right, right.replace("1§Н", "ABC"))])
    signal = {"kind": "page", "reason": "source", "parser": True, "quote": left}
    edits = [{"kind": "edit", **r} for r in changes["suggestions"]]
    snapshot = {"items": [{**item.model_dump(), "page": 1}]}
    check = SimpleNamespace(snapshot=snapshot, published_id=None)
    partial = checks.link_continuations(snapshot, {"results": {"1": [edits[0], signal]}})
    assert not partial.get("observations")
    check.progress = checks.link_continuations(
        snapshot, {"results": {"1": [*edits, signal]}, "decisions": {}}
    )
    assert not checks.awaiting_decision(list(checks.findings(check))[-1])
    check.progress["decisions"]["1-1"] = {"action": "reject"}
    assert checks.awaiting_decision(list(checks.findings(check))[-1])
