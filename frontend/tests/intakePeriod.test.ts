import { strict as assert } from "node:assert";
import { test } from "node:test";
import { factTitle } from "../src/features/assistant/common";
import { actionLabel, allowsIntakePeriod, periodLabel, summary, type Fact, type Overview } from "../src/features/facts/facts";
import { reviewPatch } from "../src/features/facts/reviewPatch";
import { caption, entriesFor } from "../src/features/timeline/entries";

const fact: Fact = {
  id: "sample", fact_type: "medication", action: "taking", intent: "actual", author: "patient",
  status: "confirmed", negated: false, dose: "20 мг", frequency: "утром", label: "Учебный препарат",
  sources: [], code: null, version: 1, source_method: "rules", date: null, precision: "unknown",
};

test("Наличие или отсутствие даты не определяет, принимает ли пациент препарат теперь", () => {
  for (const date of [null, "2024-01-01"]) {
    for (const negated of [true, false]) {
      const f = { ...fact, date, negated, action: negated ? "not_taking" : "taking" };
      assert.match(summary(f), /период не уточнён/i);
      assert.doesNotMatch(factTitle(f), /принимает/i);
      assert.match(summary({ ...f, intake_period: "current" }), negated ? /Не принимает на момент записи/ : /Принимает на момент записи/);
      const earlier = { ...f, intake_period: "past" as const };
      assert.match(factTitle(earlier), /в прошлом/i);
      assert.doesNotMatch(summary(earlier), /отмена|принимает/i);
      const result = entriesFor({ facts: [earlier], courses: [] } as unknown as Overview, [], [], true, []);
      assert.match(caption(result.entries[0]), negated ? /не принимал/i : /приём в прошлом/i);
    }
  }
});

test("Ожидание результата отличается от отрицательного анализа", () => {
  const reading: Fact = { ...fact, fact_type: "measurement", action: null, intent: null,
    measurement_context: "после нагрузки", missing: true, negated: true, result_status: "pending" };
  assert.match(summary(reading), /после нагрузки · Ожидается результат/);
  assert.match(summary({ ...reading, result_status: "not_detected" }), /Не обнаружено/);
});

test("Правка периода и дозы видна и не меняет остальную схему", () => {
  const proposed = reviewPatch({ ...fact, model_suggestion: { intake_period: "past", dose: "10 мг" } });
  assert(proposed.valid);
  assert.deepEqual(proposed.patch, { intake_period: "past", dose: "10 мг" });
  assert.deepEqual(proposed.rows.map(r => [r.before, r.after]), [["Период не уточнён", "В прошлом"], ["20 мг", "10 мг"]]);
  const updated = { ...fact, ...proposed.patch };
  assert.equal(updated.frequency, "утром");
  const reset = reviewPatch({ ...updated, model_suggestion: { intake_period: null } });
  assert.deepEqual(reset.patch, { intake_period: null });
  assert.equal(reset.rows[0].after, "Период не уточнён");
  assert.equal(({ ...updated, ...reset.patch }).dose, "10 мг");
});

test("Отрицание сохраняет время, смена на назначение или отмену очищает его", () => {
  const earlier = { ...fact, intake_period: "past" as const };
  const negative = reviewPatch({ ...earlier, model_suggestion: { negated: true } });
  assert.equal(actionLabel({ ...earlier, ...negative.patch }), "В прошлом не принимал(а)");
  for (const action of ["prescribed", "mention", "start", "change", "stop"]) {
    const change = reviewPatch({ ...earlier, model_suggestion: { action } });
    assert(change.valid);
    assert.equal(change.patch.intake_period, null);
    assert(!allowsIntakePeriod({ ...earlier, ...change.patch }));
    assert(!reviewPatch({ ...earlier, model_suggestion: { action, intake_period: "current" } }).valid);
  }
  assert(!reviewPatch({ fact_type: "event", model_suggestion: { intake_period: "past" } }).valid);
});

test("Время одной записи нельзя распространить на весь неоднородный курс", () => {
  const period = { start: null, end: null, start_precision: "unknown", end_precision: "unknown", fact_ids: ["a"] };
  const byId = new Map<string, Fact>([["a", { ...fact, intake_period: "past" }], ["b", fact]]);
  assert.match(periodLabel(period, byId), /В прошлом/);
  assert.doesNotMatch(periodLabel({ ...period, fact_ids: ["a", "b"] }, byId), /В прошлом/);
});
