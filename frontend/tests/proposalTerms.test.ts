// Запуск из frontend: npx --no-install esbuild tests/proposalTerms.test.ts --bundle --platform=node | node
import { strict as assert } from "node:assert";
import { test } from "node:test";
import type { Fact } from "../src/features/facts/facts";
import type { Concept, Proposal } from "../src/features/terminology/terminology";
import {
  canReviewProposal, externalCode, factTerm, pendingProposal, proposalDraft, termAction, termIndex, termTextError,
} from "../src/features/terminology/proposalTerms";

test("Индексы в обозначениях сохраняются и учитываются при проверке чисел", () => {
  assert.equal(termTextError("SpO₂"), undefined);
  assert.ok(termTextError("Запись ₂₀₂₄"));
});

const fact: Fact = {
  status: "unconfirmed", id: "test", version: 1, source_method: "rules", sources: [],
  fact_type: "medication", label: "Первое", term_candidate: "Первое", code: null,
  author: "patient", date: "2021-08-31", negated: false, precision: "day", review_reason: "meaning",
  quality_issue: "action", reason: "Не переносить", review_note: "Текст заметки",
  alias_candidate: { phrase: "Первое", code: "N06AX21", label: "Начальное" },
};
const term: Concept = {
  base_id: "base", original_label: "Начальное", version: 3, calculation: null, extension: false,
  fact_type: "medication", code: "N06AX21", label: "Новое название", aliases: ["Прежний синоним"], unit: null,
};
const pending: Proposal = {
  id: "term", fact_type: "medication", label: "Пример", code: "N06AX21", status: "pending",
  alias: null, unit: null, created_by: "test", created_at: "2026-01-01", reviewed_by: null,
  reviewed_at: null, version: 1, updated_by: null, updated_at: null, edited_by: null,
};

test("В сомнительном факте можно предложить термин до решения и после назначения кода", () => {
  const values = { ...fact, code: "n06ax21", label: "Уточнённое" };
  const draft = factTerm(fact, values)!;
  assert.equal(factTerm(fact)?.label, "Первое");
  assert.equal(factTerm({ ...fact, term_candidate: undefined, review_advice: "question" })?.label, "Первое");
  assert.equal(draft.aliasCandidate, undefined);
  assert.equal(factTerm(fact, { ...values, fact_type: "event" })?.aliasCandidate, undefined);
  assert.deepEqual(proposalDraft(draft), { factType: "medication", label: "Уточнённое", code: "N06AX21", unit: undefined });
  assert.deepEqual(factTerm({ ...values, alias_candidate: undefined, status: "corrected" }), draft);
  assert.equal(factTerm({ ...fact, status: "rejected" }), undefined);
  assert.equal(fact.code, null);
});

test("Черновик отбрасывает свободное описание, внутренний код и некорректную контрольную цифру", () => {
  assert.equal(proposalDraft({ factType: "event", label: "Пациент родился 01.01.2000" }).label, "");
  assert.equal(proposalDraft({ factType: "symptom", label: "Тест", code: "local:term" }).code, "");
  assert.equal(externalCode("diagnosis", "ф41.12"), "F41.12");
  assert.equal(externalCode("measurement", "39156-5"), "39156-5");
  assert.equal(externalCode("measurement", "39156-6"), "");
  assert.equal(externalCode("medication", "F41.1"), "");
  assert.equal(proposalDraft({ factType: "measurement", label: "Пример", unit: "мг/л" }).unit, "мг/л");
});

test("После переименования совпадение идёт по типу и коду, прежнему имени и синонимам", () => {
  const draft = factTerm(fact)!;
  const lookup = termIndex([term]);
  assert.equal(lookup(draft).target, term);
  assert.equal(lookup({ ...draft, code: "n06ax21", label: "Другое" }).target, term);
  assert.equal(lookup({ ...draft, code: "n06ax21", factType: "symptom" }).target, undefined);
  assert.equal(lookup({ ...draft, label: "другое" }).target, undefined);
  for (const label of ["Начальное", "новое   Название", "ПРЕЖНИЙ СИНОНИМ"]) {
    assert.equal(lookup({ ...draft, label }).named, term);
  }
  assert.equal(termIndex([])(draft).target, undefined);
});

test("Заявка резервирует название или код. Синоним не резервирует код понятия", () => {
  const draft = { factType: "medication", label: "Другое", code: "n06ax21" };
  assert.equal(pendingProposal([pending], draft), pending);
  assert.equal(pendingProposal([{ ...pending, alias: "Прежний" }], draft), undefined);
  assert.equal(pendingProposal([{ ...pending, alias: "другое" }], draft)?.id, pending.id);
  assert.equal(pendingProposal([{ ...pending, status: "rejected" }], draft), undefined);
  assert.equal(pendingProposal([pending], { ...draft, factType: "symptom" }), undefined);
  assert.equal(canReviewProposal(pending, draft.factType, "expert"), true);
  assert.equal(canReviewProposal(pending, draft.factType, "doctor"), false);
  assert.equal(canReviewProposal({ ...pending, import_id: "batch" }, draft.factType, "expert"), false);
});

test("Эксперт публикует напрямую, врач подаёт заявку. Код обязателен при публикации нового диагноза", () => {
  for (const alias of [true, false]) {
    const doctor = termAction("doctor", alias, "diagnosis")!;
    const expert = termAction("expert", alias, "diagnosis")!;
    assert.equal(doctor.url, "/api/terminology");
    assert.equal(doctor.requiresCode, false);
    assert.equal(expert.url, "/api/terminology/publish");
    assert.equal(expert.requiresCode, !alias);
    assert.equal(termAction("admin", alias, "diagnosis"), undefined);
  }
  assert.equal(termAction("expert", false, "medication")?.requiresCode, false);
});
