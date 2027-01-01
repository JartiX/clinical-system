"""Загрузка неоднозначного PDF, сохранение диагностики и допуск к публикации."""

import pytest

from . import test_guideline_checks as checks
from .test_editorial_flow import DRAFTS, IMPORT, LIBRARY
from .test_guideline_pdf import _pdf

client = checks.client
expert = checks.expert
worker = checks.worker

DATA = {"guideline_code": "KR789", "title": "Проверка загрузки", "version": "Учебная редакция"}
SOURCE = _pdf(
    "",
    "2. Раздел проверки\n• Проверить показатель. Уровень убедительности рекомендаций С "
    "(уровень достоверности доказательств).\n"
    "Комментарий: Уточнить границы.\n• Проверить следующее. УУР A, УДД 3.",
)


def _upload(expert, data=SOURCE, **options):
    return expert.post(
        LIBRARY + "/preview", files={"file": ("учебный.pdf", data)}, data={**DATA, **options},
    )


def _publication(draft):
    return {
        "draft_id": draft["id"], "draft_version": draft["version"], "previous": draft["previous"],
        "document": draft["document"], "revision": draft["revision"], "kind": "import",
        "verified": True, "reason": "Проверено по оригиналу",
    }


def test_source_boundaries_are_read_only_and_follow_the_current_comment(expert):
    source = _pdf(
        "1. Раздел проверки\n• Проверить показатель. УУР A, УДД 3.\n"
        "Комментарий: Уточнить границы.",
        "Продолжение пояснения на следующем листе.\n• Проверить следующее. УУР A, УДД 3.",
    )
    preview = expert.post(
        LIBRARY + "/preview?include_sources=true",
        files={"file": ("учебный.pdf", source)},
        data={**DATA, "public_pdf": "true", "keep_original": "true"},
    ).raise_for_status().json()
    assert preview["continuations"] == {"K001": 2}
    path = DRAFTS + "/" + preview["draft_id"]
    initial = expert.get(path).raise_for_status().json()
    assert "continuations" not in initial and "section_boundaries" not in initial
    ready = expert.get(path + "?include_sources=true").raise_for_status().json()
    assert ready["continuations"] == {"K001": 2}
    initial.pop("updated_at")
    assert expert.post(DRAFTS, json={**initial, "continuations": {"K001": 2}}).status_code == 422
    initial["document"]["items"][0]["comment"] = "Настройка см. раздел 2.3 «Общие правила»."
    corrected = expert.post(DRAFTS + "?include_sources=true", json=initial).raise_for_status().json()
    assert corrected["section_boundaries"]["K001"]["start"] == 0
    assert corrected["section_boundaries"]["K001"]["kind"] == "context"
    assert corrected["continuations"] == {}
    assert "section_boundaries" not in expert.get(path).json()


def test_preview_draft_and_publish_require_both_confirmations(expert):
    preview = _upload(expert).raise_for_status().json()
    assert not expert.get(DRAFTS).json()
    assert preview["pdf_issues"] == [{"page": 1, "reason": "unreadable"}]
    first, second = preview["document"]["items"]
    assert first["udd"] == "not_stated" and first["page"] == 2 and second["udd"] == 3
    result = _upload(expert, public_pdf="true", keep_original="true").raise_for_status().json()
    url = DRAFTS + "/" + result["draft_id"]
    draft = expert.get(url).raise_for_status().json()
    assert draft["pdf_issues"] == preview["pdf_issues"]
    # Старый клиент при редактировании не передаёт серверные замечания.
    edit = {k: v for k, v in draft.items() if k not in ("updated_at", "pdf_issues")}
    edit["document"]["items"][1]["comment"] = "Закончена ручная вычитка."
    expert.post(DRAFTS, json=edit).raise_for_status()
    saved = expert.get(url).raise_for_status().json()
    assert saved["version"] == 2 and saved["pdf_issues"] == preview["pdf_issues"]
    publish = _publication(saved)
    assert expert.post(IMPORT, json={**publish, "confirm_pdf_issues": True}).status_code == 422
    for value in (False, None, "true", 1):
        body = {**publish, "confirm_not_stated": True, "confirm_pdf_issues": value}
        assert expert.post(IMPORT, json=body).status_code == 422
    assert not expert.get(LIBRARY).json()
    response = expert.post(IMPORT, json={**publish, "confirm_not_stated": True, "confirm_pdf_issues": True})
    assert response.raise_for_status().json()["count"] == 2
    assert any(item["udd"] == "not_stated" for item in expert.get(LIBRARY).json())


def test_pdf_check_can_start_from_preview_and_preserve_warnings(expert, worker):
    result = _upload(
        expert, public_pdf="true", check_revision=checks._consent(expert)["route_revision"],
    ).raise_for_status().json()
    check = result["check"]
    assert check["status"] == "queued" and check["pages"] == 2 and not worker.calls
    url = DRAFTS + "/" + check["draft_id"]
    draft = expert.get(url).raise_for_status().json()
    assert draft["pdf_issues"] == result["pdf_issues"]
    assert expert.post(IMPORT, json={**_publication(draft), "confirm_not_stated": True}).status_code == 409
    assert worker.run() and worker.run()
    path = checks.ROOT + "/" + check["id"]
    report = expert.get(path).raise_for_status().json()
    assert report["done"] == 2
    for finding in report["findings"]:
        action = "reviewed" if finding["kind"] in {"page", "unmatched"} else "reject"
        report = checks._decide(expert, path, report, finding["key"], action)
    assert report["pending"] == 0
    draft = expert.get(url).raise_for_status().json()
    assert draft["pdf_issues"] == result["pdf_issues"]
    assert expert.post(IMPORT, json=_publication(draft)).status_code == 422
    expert.post(IMPORT, json={**_publication(draft), "confirm_not_stated": True}).raise_for_status()


@pytest.mark.parametrize("data", [_pdf(""), _pdf("1. Раздел\n• Нет данных. УУР А (УДД 6).")])
def test_no_publishable_draft_from_unreadable_or_invalid_levels(expert, data):
    response = _upload(expert, data, public_pdf="true", keep_original="true")
    assert response.status_code == 422 and "PDF" in response.json()["detail"]
    assert not expert.get(DRAFTS).json()
