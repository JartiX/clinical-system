"""Сверка вымышленной КР через HTTP. Вместо модели — локальные ответы на изображения."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.hypotheses import checks
from app.model_gateway import Gateway, GatewayError

from . import test_editorial_flow as editorial
from .test_auth import LOGOUT, PASSWORD, USERS, login
from .test_editorial_flow import DRAFTS, EDITIONS, IMPORT, _draft, _publish
from .test_guideline_pdf import _pdf

client = editorial.client
expert = editorial.expert
edit = editorial.edit
ROOT = "/api/guidelines/checks"
PDF = _pdf(*(f"Учебная страница {n}" for n in range(1, 8)))


@pytest.fixture
def worker(engine, monkeypatch):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "model_provider", "local")
    monkeypatch.setattr(settings, "local_litellm_url", "http://127.0.0.1:8123")
    monkeypatch.setattr(settings, "local_litellm_model", "test-vision")
    state = SimpleNamespace(factory=factory, calls=[], callback=None, run=lambda: checks.run_next(factory))

    def complete(gateway, prompt, *, page_image, next_image=None):
        assert gateway.data_class == "guideline" and page_image.startswith(b"\xff\xd8")
        items = json.loads(prompt.rsplit("\n", 1)[1])
        state.calls.append([item["id"] for item in items])
        if state.callback:
            state.callback()
        edits = []
        if items:
            first = items[0]["text"].split()[0]
            edits = [
                {"id": "K001", "field": "text", "before": first, "after": first + ","},
                {"id": "K001", "field": "text", "before": "текст", "after": "текста"},
            ]
        return json.dumps(
            {
                "items": [{"id": item["id"], "visible": True} for item in items],
                "suggestions": edits,
                "needs_review": len(state.calls) == 7,
            }
        )

    monkeypatch.setattr(Gateway, "complete", complete)
    return state


def _consent(c):
    return {"confirmed": True, "route_revision": c.get(ROOT).json()["revision"]}


def _upload(c, body, pdf=PDF):
    return c.post(ROOT, files={"source": ("test.pdf", pdf)}, data={"request": json.dumps(body)})


def _start(c, edit, draft=None):
    target = (
        {"draft_id": draft["id"], "draft_version": draft["version"]}
        if draft
        else {"edition_id": edit["previous"]}
    )
    result = _upload(c, {**target, **_consent(c)})
    assert result.status_code == 200, result.text
    return ROOT + "/" + result.json()["id"]


def _decide(c, url, report, key, action, status=200):
    response = c.post(
        url + "/decision",
        json={
            "key": key,
            "action": action,
            "updated_at": report["updated_at"],
            "draft_version": report["draft_version"],
        },
    )
    assert response.status_code == status, response.text
    return response.json()


def test_expert_consent_rights_and_duplicate_upload(expert, edit, worker):
    params = {"edition_id": edit["previous"], **_consent(expert)}
    assert _upload(expert, {**params, "confirmed": False}).status_code == 409
    assert _upload(expert, params, _pdf("Одна страница")).status_code == 422
    url = _start(expert, edit)
    assert _start(expert, edit) == url
    assert _upload(expert, params, _pdf(*(["Другая копия"] * 7))).status_code == 409
    assert worker.run()
    assert expert.get(url + "/pages/1").content.startswith(b"\xff\xd8")
    assert expert.get(url + "/pages/8").status_code == 404
    login(expert, "doctor")
    for path in (ROOT, url, url + "/pages/1"):
        assert expert.get(path).status_code == 403
    assert _upload(expert, params).status_code == 403
    login(expert)
    assert (
        expert.post(USERS, json={"login": "peer", "password": PASSWORD, "role": "expert"}).status_code == 201
    )
    login(expert, "peer")
    report = expert.get(url).json()
    assert report["readonly"] and not report["owned"]
    assert expert.post(url + "/draft", json={}).status_code == 409
    assert expert.get(url + "/pages/1").status_code == 404
    assert expert.post(url + "/control", json={"action": "pause"}).status_code == 409
    assert len(expert.get(ROOT).json()["checks"]) == 1


def test_preview_reuses_only_one_draft_and_discard_clears_check(expert, edit, worker):
    preview = editorial.LIBRARY + "/preview"
    files = {
        "file": ("KR789.json", json.dumps(edit["document"]).encode()),
        "original_pdf": ("source.pdf", PDF),
    }
    data = {"check_revision": _consent(expert)["route_revision"], "public_pdf": "true"}
    response = expert.post(preview, files=files, data=data)
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    repeated = expert.post(preview, files=files, data=data)
    assert repeated.json()["check"]["id"] == check["id"]
    assert [row["id"] for row in expert.get(DRAFTS).json()] == [check["draft_id"]]
    url = ROOT + "/" + check["id"]
    discard = DRAFTS + "/" + check["draft_id"] + "/discard"
    assert expert.post(discard, json={"version": 1}).status_code == 409
    assert expert.post(url + "/control", json={"action": "pause"}).status_code == 200
    assert expert.post(discard, json={"version": 1}).status_code == 204
    assert expert.get(url).status_code == 404 and not worker.run()


def test_reopen_apply_two_edits_undo_and_publish(expert, edit, worker):
    url = _start(expert, edit)
    assert expert.post(LOGOUT).status_code == 204
    for _ in range(7):
        assert worker.run()
    assert not worker.run()
    assert worker.calls == [[], [], ["K001"], [], [], [], []]
    login(expert, "expert")
    assert _start(expert, edit) == url
    assert not worker.run()
    report = expert.get(url).json()
    assert (report["status"], report["done"], report["pending"]) == ("completed", 7, 3)
    assert [row["kind"] for row in report["findings"]] == ["edit", "edit", "page"]
    _decide(expert, url, report, "7-0", "apply", 422)
    updated = _decide(expert, url, report, "3-0", "reject")
    assert not updated["draft_id"] and updated["pending"] == 2
    _decide(expert, url, report, "3-1", "apply", 409)
    updated = _decide(expert, url, updated, "3-0", "undo")
    updated = _decide(expert, url, updated, "3-0", "apply")
    updated = _decide(expert, url, updated, "3-1", "apply")
    draft_url = DRAFTS + "/" + updated["draft_id"]

    def draft_text():
        return expert.get(draft_url).json()["document"]["items"][0]["text"]

    assert draft_text() == "Полный, текста пункта 1"
    updated = _decide(expert, url, updated, "3-0", "undo")
    assert draft_text() == "Полный текста пункта 1"
    updated = _decide(expert, url, updated, "3-0", "apply")
    updated = _decide(expert, url, updated, "7-0", "reviewed")
    assert updated["pending"] == 0
    draft = expert.get(draft_url).json()
    assert draft["document"]["items"][0]["text"] == "Полный, текста пункта 1"
    assert draft["original"]["items"][0]["text"] == "Полный текст пункта 1"
    published = _publish(
        expert,
        {
            **edit,
            "verified": True,
            "document": draft["document"],
            "draft_id": draft["id"],
            "draft_version": draft["version"],
        },
    )["previous"]
    final = expert.get(url).json()
    assert final["published_id"] == published and final["readonly"]
    assert expert.get(draft_url).status_code == 404
    assert expert.get(EDITIONS + published).json()["document"] == draft["document"]
    _decide(expert, url, final, "3-0", "undo", 409)


def test_draft_conflicts_preserve_manual_edits(expert, edit, worker):
    draft = _draft(expert, edit)
    url = _start(expert, edit, draft)
    publish = {**edit, "verified": True, "draft_id": draft["id"], "draft_version": 1}
    assert expert.post(IMPORT, json=publish).status_code == 409
    for _ in range(3):
        assert worker.run()
    report = expert.get(url).json()
    draft["document"]["items"][0]["text"] = "Правка эксперта в другой вкладке"
    saved = expert.post(DRAFTS, json=draft)
    assert saved.status_code == 200
    _decide(expert, url, report, "3-0", "apply", 409)
    current = expert.get(url).json()
    assert current["draft_version"] == 2
    _decide(expert, url, current, "3-0", "apply", 409)
    assert expert.get(url).json()["pending"] == 2
    current_draft = expert.get(DRAFTS + "/" + draft["id"]).json()
    assert current_draft == saved.json()
    assert current_draft["document"]["items"][0]["text"] == "Правка эксперта в другой вкладке"


def test_original_draft_persists_decisions_and_links_publication(expert, edit, worker):
    draft = _draft(expert, edit)
    url = _start(expert, edit, draft)
    for _ in range(7):
        assert worker.run()
    result = _decide(expert, url, expert.get(url).json(), "3-1", "apply")
    result = _decide(expert, url, result, "3-0", "reject")
    result = _decide(expert, url, result, "7-0", "reviewed")
    assert result["draft_id"] == draft["id"] and result["draft_version"] == 2
    saved = expert.get(DRAFTS + "/" + draft["id"]).json()
    assert saved["reviewed_ids"] == []
    assert saved["document"]["items"][0]["text"] == "Исправленный текста"
    published = _publish(
        expert,
        {
            **edit,
            "verified": True,
            "document": saved["document"],
            "draft_id": draft["id"],
            "draft_version": 2,
        },
    )["previous"]
    report = expert.get(url).json()
    assert report["published_id"] == published and report["readonly"]
    assert [row["decision"]["action"] for row in report["findings"]] == ["reject", "apply", "reviewed"]


def test_pause_retry_and_provider_change(expert, edit, worker, monkeypatch):
    url = _start(expert, edit)
    control = url + "/control"
    resume = {"action": "resume", **_consent(expert)}
    assert worker.run()
    assert expert.post(control, json={"action": "pause"}).status_code == 200
    assert not worker.run()
    assert expert.post(control, json={"action": "resume"}).status_code == 409
    assert expert.post(control, json=resume).status_code == 200

    def fail():
        raise GatewayError("unavailable")

    worker.callback = fail
    assert worker.run()
    stopped = expert.get(url).json()
    assert stopped["status"] == "paused" and stopped["failures"] == {"2": "unavailable"}
    assert not worker.run()
    worker.callback = None
    assert expert.post(control, json=resume).status_code == 200
    monkeypatch.setattr(settings, "model_provider", "openrouter")
    monkeypatch.setattr(settings, "litellm_url", "https://example.invalid")
    monkeypatch.setattr(settings, "litellm_model", "other-vision")
    assert not worker.run()
    assert expert.get(url).json()["problem"] == "route"
    assert expert.post(control, json=resume).status_code == 409
    assert len(worker.calls) == 2
    monkeypatch.setattr(settings, "model_provider", "local")
    monkeypatch.setattr(settings, "local_litellm_model", "new-vision")
    assert expert.post(control, json={"action": "resume", **_consent(expert)}).status_code == 200
    assert worker.run() and worker.run()
    assert worker.calls == [[], [], [], ["K001"]]
    assert expert.get(url).json()["done"] == 3


def test_publication_during_call_discards_late_result(expert, edit, worker):
    url = _start(expert, edit)
    assert worker.run() and worker.run()
    worker.callback = lambda: _publish(expert, {**edit, "verified": True})
    assert worker.run()
    stale = expert.get(url).json()
    assert stale["readonly"] and stale["status"] == "paused" and stale["problem"] == "edition"
    assert stale["done"] == 2 and stale["findings"] == []
    assert not worker.run()


def test_pause_during_call_waits_for_current_page(expert, edit, worker):
    url = _start(expert, edit)
    control = url + "/control"
    resume = {"action": "resume", **_consent(expert)}
    responses = []

    def pause_inflight():
        responses.append(expert.post(control, json={"action": "pause"}))
        responses.append(expert.post(control, json=resume))

    worker.callback = pause_inflight
    assert worker.run()
    assert [r.status_code for r in responses] == [200, 409]
    assert responses[0].json()["inflight"] == 1
    report = expert.get(url).json()
    assert report["status"] == "paused" and report["done"] == 1 and not report["inflight"]
    assert not worker.run()
    worker.callback = None
    assert expert.post(control, json=resume).status_code == 200
    assert worker.run() and worker.run()
    assert worker.calls == [[], [], ["K001"]]


def test_stale_paused_attempt_cannot_write_after_publication(expert, edit, worker, monkeypatch):
    draft = _draft(expert, edit)
    url = _start(expert, edit, draft)
    body = {**edit, "verified": True, "draft_id": draft["id"], "draft_version": 1}
    confirmed = {**body, "confirm_incomplete_check": True}
    results = []

    def interrupt():
        results.append(expert.post(url + "/control", json={"action": "pause"}).status_code)
        results.append(expert.post(IMPORT, json=confirmed).status_code)
        monkeypatch.setattr(checks, "LEASE", timedelta(0))
        results.append(worker.run())
        results.append(expert.get(url).json()["problem"])
        results.append(expert.post(IMPORT, json=body).status_code)
        results.append(expert.post(IMPORT, json=confirmed).status_code)

    worker.callback = interrupt
    assert worker.run()
    assert results == [200, 409, False, "interrupted", 409, 200]
    report = expert.get(url).json()
    assert report["published_id"] and report["readonly"] and report["status"] == "partial"
    assert not report["inflight"] and report["done"] == 0
    assert not worker.run()


def test_parallel_decisions_survive_page_completion(expert, edit, worker):
    url = _start(expert, edit)
    for _ in range(3):
        assert worker.run()
    before = expert.get(url).json()
    results = []

    def decide_during_call():
        results.append(_decide(expert, url, before, "3-0", "reject"))
        results.append(worker.run())

    worker.callback = decide_during_call
    assert worker.run()
    assert results[0]["inflight"] == 4 and results[1] is False
    _decide(expert, url, before, "3-1", "reject", 409)
    report = _decide(expert, url, results[0], "3-1", "apply")
    assert report["done"] == 4 and report["pending"] == 0


def test_private_draft_and_revoked_access(expert, edit, worker, session):
    from sqlalchemy import update

    from app.models import Account

    draft = _draft(expert, edit)
    url = _start(expert, edit, draft)
    login(expert)
    assert (
        expert.post(USERS, json={"login": "peer", "password": PASSWORD, "role": "expert"}).status_code == 201
    )
    login(expert, "peer")
    assert not expert.get(ROOT).json()["checks"]
    assert expert.get(url).status_code == 404
    assert expert.get(url + "/pages/1").status_code == 404
    assert expert.post(url + "/control", json={"action": "pause"}).status_code == 404
    session.execute(update(Account).where(Account.login == "expert").values(active=False))
    session.commit()
    assert not worker.run() and not worker.calls
    session.execute(update(Account).where(Account.login == "expert").values(active=True))
    session.commit()
    login(expert, "expert")
    report = expert.get(url).json()
    assert report["problem"] == "access" and report["status"] == "paused"


def test_linked_manual_draft_is_idempotent_and_preserves_edits(expert, edit, worker):
    url = _start(expert, edit)
    assert worker.run()
    link = expert.post(url + "/draft", json={}).json()
    assert link == {"id": expert.get(url).json()["draft_id"]}
    draft_url = DRAFTS + "/" + link["id"]
    manual = expert.get(draft_url).json()
    assert manual["document"] == manual["original"]
    manual.pop("updated_at")
    manual["document"]["items"][0]["page"] = 4
    saved = expert.post(DRAFTS, json=manual)
    assert saved.status_code == 200
    assert expert.post(url + "/draft", json={}).json() == link
    assert expert.get(draft_url).json() == saved.json()
    assert len(expert.get(DRAFTS).json()) == 1
    assert worker.run() and worker.run()
    _decide(expert, url, expert.get(url).json(), "3-0", "apply", 409)
    assert expert.get(draft_url).json() == saved.json()


def test_retry_partial_only_revisits_failed_page(expert, edit, worker):
    url = _start(expert, edit)

    def skip_page():
        if len(worker.calls) == 2:
            raise GatewayError("privacy")

    worker.callback = skip_page
    for _ in range(7):
        assert worker.run()
    report = expert.get(url).json()
    assert report["status"] == "partial" and report["failures"] == {"2": "privacy"}
    report = _decide(expert, url, report, "3-0", "reject")
    assert expert.post(url + "/control", json={"action": "resume", **_consent(expert)}).status_code == 200
    assert worker.run() and not worker.run()
    updated = expert.get(url).json()
    assert updated["status"] == "completed" and updated["done"] == 7
    assert updated["findings"] == report["findings"] and len(worker.calls) == 8


@pytest.mark.parametrize("span", [False, True])
def test_addition_requires_details_and_protects_manual_changes(expert, edit, worker, monkeypatch, span):
    from app.hypotheses import comparison

    point = "Рекомендуется сверять номера разделов с учебным оригиналом."
    details = {"section_no": "1", "section": "Пример", "uur": "B", "udd": 2}
    layer = f"1 Пример\n{point}\nУУР B УДД 2"
    layers = layer.split(" с ", 1) if span else [layer, "Соседняя страница"]
    if span:
        layers[1] = "с " + layers[1]
    monkeypatch.setattr(comparison, "render_page", lambda pdf, page: (b"image", layers[page - 1]))

    def complete(*args, **kwargs):
        return json.dumps(
            {
                "items": [],
                "suggestions": [],
                "needs_review": False,
                "additions": [{"text": point, "comment": "", **details}],
            }
        )

    monkeypatch.setattr(Gateway, "complete", complete)
    url = _start(expert, edit)
    assert worker.run()
    report = expert.get(url).json()
    assert report["sections"] and report["findings"][0]["kind"] == "addition"
    assert report["findings"][0].get("end_page") == (2 if span else None)
    _decide(expert, url, report, "1-0", "apply", 422)

    def apply(current):
        response = expert.post(
            url + "/decision",
            json={
                "key": "1-0",
                "action": "apply",
                "details": details,
                "updated_at": current["updated_at"],
                "draft_version": current["draft_version"],
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    applied = apply(report)
    draft_url = DRAFTS + "/" + applied["draft_id"]
    draft = expert.get(draft_url).json()
    assert draft["document"]["items"][0]["text"] == point
    assert draft["document"]["items"][0]["id"] == "K002"
    undone = _decide(expert, url, applied, "1-0", "undo")
    assert len(expert.get(draft_url).json()["document"]["items"]) == 1
    apply(undone)
    draft = expert.get(draft_url).json()
    draft.pop("updated_at")
    draft["document"]["items"][0]["text"] = "Исправлено экспертом"
    assert expert.post(DRAFTS, json=draft).status_code == 200
    _decide(expert, url, expert.get(url).json(), "1-0", "undo", 409)
    assert expert.get(draft_url).json()["document"] == draft["document"]


def test_saved_original_survives_manual_publication(expert, edit, worker):
    preview = editorial.LIBRARY + "/preview"
    files = {
        "file": ("KR789.json", json.dumps(edit["document"]).encode()),
        "original_pdf": ("source.pdf", PDF),
    }
    data = {"keep_original": "true", "public_pdf": "true"}
    assert expert.post(preview, files=files, data={"keep_original": "true"}).status_code == 422
    response = expert.post(preview, files=files, data=data)
    assert response.status_code == 200, response.text
    saved = response.json()
    key = saved["draft_id"]
    assert key in expert.get(ROOT).json()["originals"]
    assert not worker.run()
    original = editorial.LIBRARY + "/originals/"
    assert expert.get(original + key + "/pages/1").content.startswith(b"\xff\xd8")
    login(expert)
    assert (
        expert.post(USERS, json={"login": "peer", "password": PASSWORD, "role": "expert"}).status_code == 201
    )
    login(expert, "peer")
    assert expert.get(original + key + "/pages/1").status_code == 404
    assert key not in expert.get(ROOT).json()["originals"]
    login(expert, "expert")
    edition = _publish(
        expert,
        {**saved, "draft_version": 1, "verified": True, "kind": "import", "reason": "Проверка оригинала"},
    )["previous"]
    assert edition in expert.get(ROOT).json()["originals"]
    assert expert.get(original + edition + "/pages/1").status_code == 200
    request = {"edition_id": edition, **_consent(expert)}
    assert _upload(expert, request, _pdf(*(["Замена"] * 7))).status_code == 409
    response = expert.post(ROOT, data={"request": json.dumps(request)})
    assert response.status_code == 200, response.text
    assert worker.run()
    assert expert.post(ROOT, data={"request": json.dumps(request)}).json()["id"] == response.json()["id"]
    login(expert, "doctor")
    assert expert.get(original + edition + "/pages/1").status_code == 403


def test_seed_attaches_only_matching_edition(expert, edit, worker, session, tmp_path):
    from app.hypotheses.import_guidelines import seed_guidelines

    edition = edit["previous"]
    source = expert.get(EDITIONS + edition).json()["document"]
    params = {"edition_id": edition, **_consent(expert)}
    assert expert.post(ROOT, data={"request": json.dumps(params)}).status_code == 422
    path = tmp_path / "KR789.json"
    path.with_suffix(".pdf").write_bytes(PDF)
    path.write_text(json.dumps(edit["document"]))
    assert seed_guidelines(session, tmp_path) == 0
    session.commit()
    assert edition not in expert.get(ROOT).json()["originals"]
    path.write_text(json.dumps(source))
    assert seed_guidelines(session, tmp_path) == 0
    session.commit()
    assert edition in expert.get(ROOT).json()["originals"]
    draft = _draft(expert, edit)
    params = {"draft_id": draft["id"], "draft_version": draft["version"], **_consent(expert)}
    result = expert.post(ROOT, data={"request": json.dumps(params)})
    assert result.status_code == 200, result.text
    assert worker.run()


def test_unchanged_edition_can_gain_an_original(expert, edit, worker):
    source = expert.get(EDITIONS + edit["previous"]).json()["document"]
    preview = expert.post(
        editorial.LIBRARY + "/preview",
        files={"file": ("KR789.json", json.dumps(source).encode()), "original_pdf": ("source.pdf", PDF)},
        data={"keep_original": "true", "public_pdf": "true"},
    ).json()
    response = expert.post(
        IMPORT,
        json={
            **preview,
            "draft_version": 1,
            "verified": True,
            "kind": "import",
            "reason": "Прикрепление оригинала",
        },
    )
    assert response.status_code == 200 and not response.json()["changed"]
    assert edit["previous"] in expert.get(ROOT).json()["originals"]
    assert not expert.get(DRAFTS).json()
    assert not worker.run()


def test_remote_scan_resume_preserves_results_and_report(expert, edit, worker, monkeypatch):
    from uuid import UUID

    from app.hypotheses import comparison
    from app.model_gateway import route_for, route_revision
    from app.models import GuidelineCheck

    monkeypatch.setattr(comparison, "render_page", lambda _, n: (b"\xff\xd8", "" if n == 1 else "Страница"))
    monkeypatch.setattr(settings, "model_provider", "openrouter")
    monkeypatch.setattr(settings, "litellm_url", "https://example.invalid")
    monkeypatch.setattr(settings, "litellm_model", "vision")
    data = _pdf("", *["Страница"] * 6)
    body = {"edition_id": edit["previous"], **_consent(expert)}
    old = route_revision(route_for("guideline"))
    assert _upload(expert, {**body, "route_revision": old}, data).status_code == 409
    key = _upload(expert, body, data).json()["id"]
    url = ROOT + "/" + key
    with worker.factory.begin() as s:
        record = s.get(GuidelineCheck, UUID(key))
        record.route = old
        record.progress = {k: v for k, v in record.progress.items() if k != "scans"}
    for _ in range(7):
        assert worker.run()
    report = expert.get(url).json()
    assert report["failures"] == {"1": "no_layer"} and report["done"] == 6
    assert len(worker.calls) == 6 and report["passages"][0]["id"] == "K001"
    report = _decide(expert, url, report, "3-0", "reject")
    assert expert.post(url + "/control", json={"action": "resume", **_consent(expert)}).status_code == 200
    assert worker.run() and not worker.run()
    updated = expert.get(url).json()
    assert updated["visual_pages"] == [1] and updated["status"] == "completed"
    assert updated["findings"][0]["page"] == 1 and updated["findings"][0]["visual"]
    assert updated["findings"][1:] == report["findings"] and len(worker.calls) == 7


def test_apply_and_undo_grade_is_numeric(expert, edit, worker, monkeypatch):
    observed = {}

    def grade(self, prompt, **kwargs):
        items = json.loads(prompt.splitlines()[-1])
        if isinstance(items, dict):
            # Пустой учебный слой требует независимого чтения подписи.
            point = items["items"][0]
            row = observed[point["id"]]
            return json.dumps({
                "items": [point], "suggestions": [], "needs_review": False,
                "quote": f"{row['text']} || УУР {row['uur']} УДД {row['udd'] % 5 + 1}",
            })
        observed.update({item["id"]: item for item in items})
        return json.dumps(
            {
                "items": [{"id": i["id"], "visible": True} for i in items],
                "suggestions": [
                    {"id": i["id"], "field": "udd", "before": str(i["udd"]), "after": str(i["udd"] % 5 + 1)}
                    for i in items
                ],
                "needs_review": False,
            }
        )

    monkeypatch.setattr(Gateway, "complete", grade)
    url = _start(expert, edit)
    for _ in range(3):
        assert worker.run()
    report = expert.get(url).json()
    before = report["passages"][0]["udd"]
    assert report["findings"][0]["visual_grade"]["state"] == "confirmed"
    applied = _decide(expert, url, report, "3-0", "apply")
    draft = DRAFTS + "/" + applied["draft_id"]
    assert expert.get(draft).json()["document"]["items"][0]["udd"] == before % 5 + 1
    _decide(expert, url, applied, "3-0", "undo")
    assert expert.get(draft).json()["document"]["items"][0]["udd"] == before
