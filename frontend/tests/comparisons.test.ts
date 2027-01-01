// Запуск из frontend: npx --no-install esbuild tests/comparisons.test.ts --bundle --platform=node | node
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { afterComparison, comparisonKey, type Comparison } from "../src/features/facts/facts";

const groups: Comparison[] = ["a", "b", "c"].map(id => ({
  id, kind: "similar", revision: "initial",
  entries: [{ fact_id: id + "1", source: 0 }, { fact_id: id + "2", source: 0 }],
}));

test("После решения открывается следующая группа, для последней — предыдущая или пустая очередь", () => {
  const [a, b, c] = groups;
  assert.deepEqual(afterComparison(groups, b, "same_event"), { archive: false, id: "c" });
  assert.deepEqual(afterComparison(groups, c, "separate"), { archive: false, id: "b" });
  assert.deepEqual(afterComparison([a], a, "same_event"), { archive: false, id: undefined });
  assert.deepEqual(afterComparison(groups, b, "unresolved"), { archive: false, id: "b" });
});

test("Пересмотр остаётся на своей группе, «Неясно» возвращает её в очередь", () => {
  const archived: Comparison[] = groups.map(group => ({ ...group, decision: "same_event" }));
  assert.deepEqual(afterComparison(archived, archived[0], "separate"), { archive: true, id: "a" });
  assert.deepEqual(afterComparison(archived, archived[1], "unresolved"), { archive: false, id: "b" });
});

test("Обновление тех же данных сохраняет форму, смена группы, цитат или решения её сбрасывает", () => {
  const [a, b] = groups;
  const before = comparisonKey(a);
  assert.equal(comparisonKey({ ...a, entries: [...a.entries] }), before);
  assert.notEqual(comparisonKey(b), before);
  assert.notEqual(comparisonKey({ ...a, revision: "changed" }), before);
  assert.notEqual(comparisonKey({ ...a, decision: "unresolved" }), before);
  assert.notEqual(comparisonKey({ ...a, reviewed_at: "2026-01-01" }), before);
});
