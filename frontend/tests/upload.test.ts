// Запуск из frontend: npx --no-install esbuild tests/upload.test.ts --bundle --platform=node | node
import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { isPrivatePackage, readPrivatePackage } from "../src/features/upload/privatePackage";
import { mergeNames, selectedNames } from "../src/features/upload/tableNames";
import { resolvePatient, uploadSelection, type Choice } from "../src/features/upload/uploadSelection";

const destination = { code: "TEST01", kind: "synthetic", existing: true, aliasesRevision: "old" };
const files = [new File(["test"], "анкета.CSV")];
const table = (file: string, name: string) => ({
  file, has_name_column: true, names: [{ name, rows: 1 }], unnamed_rows: 0, error: null,
});
const tables = [table(files[0].name, "Тест Ёж")];
const state = {
  files, destination, bound: destination, expert: false, busy: false, previewAllowed: true,
  preview: { files, destination, tables }, knownAliases: [], aliases: ["Тест Ёж"], choices: new Map<string, Choice>(),
};

test("Сверка имён учитывает нормализацию, карту и удаление таблиц", () => {
  const both = [...tables, table("другая.csv", "тест_еж")];
  assert.deepEqual(mergeNames(both), [{ name: "Тест Ёж", rows: 2, files: ["анкета.CSV", "другая.csv"] }]);
  assert.deepEqual(selectedNames(both, [], false), ["Тест Ёж"]);
  assert.deepEqual(selectedNames(both, [], true), []);
  assert.deepEqual(selectedNames(both, ["тест_еж", "Иное"], true), ["тест_еж"]);
  assert.deepEqual(selectedNames([...both, table("три.csv", "Иное")], [], false), []);
});

test("Таблицы до выбора карты, согласия и ответа остаются заблокированы", () => {
  for (const kind of [null, "personal", "deidentified"]) {
    const s = uploadSelection({ ...state, bound: null, destination: { ...destination, kind } });
    assert.equal(s.previewEnabled || s.canSubmit, false);
  }
  const waiting = uploadSelection({ ...state, previewAllowed: false });
  assert.equal(waiting.needsPreview, true);
  assert.equal(waiting.previewEnabled || waiting.canSubmit, false);
  assert.equal(uploadSelection({ ...state, preview: null }).readingNames, true);
  const failure = uploadSelection({ ...state, preview: { files, destination, tables: null } });
  assert.equal(failure.previewError, true);
  assert.equal(failure.canSubmit, false);
  assert.equal(uploadSelection({ ...state, aliases: [] }).canSubmit, false);
  assert.equal(uploadSelection({ ...state, aliases: [], knownAliases: ["Тест Ёж"] }).canSubmit, true);
  assert.equal(uploadSelection(state).canSubmit, true);
});

test("Ответ для старых файлов, другой карты или ревизии не разрешает отправку", () => {
  const nextFiles = [new File(["other"], files[0].name)];
  assert.equal(uploadSelection({ ...state, files: nextFiles }).canSubmit, false);
  for (const next of [{ ...destination, code: "TEST02" }, { ...destination, aliasesRevision: "new" }]) {
    const changed = uploadSelection({ ...state, destination: next });
    assert.equal(changed.changed, true);
    assert.equal(changed.previewEnabled || changed.canSubmit, false);
    assert.equal(changed.canTransfer, true);
    const transferred = uploadSelection({ ...state, destination: next, bound: next });
    assert.equal(transferred.readingNames, true);
    assert.equal(transferred.canSubmit, false);
  }
  const created = uploadSelection({ ...state, bound: { ...destination, existing: false } });
  assert.equal(created.createdElsewhere, true);
  assert.equal(created.canSubmit, false);
});

test("Все совпадения требуют решения, повтор во время отправки исключён", () => {
  const args = { ...state, files: [new File([], "a.txt"), new File([], "b.txt")],
    conflicts: ["a.txt", "b.txt"].map(file => ({ file, existing_received_at: "2026-01-01" })) };
  const choices = new Map<string, Choice>([["a.txt", "version"]]);
  assert.equal(uploadSelection({ ...args, choices }).canSubmit, false);
  choices.set("b.txt", "separate");
  assert.equal(uploadSelection({ ...args, choices }).canSubmit, true);
  const busy = uploadSelection({ ...args, choices, busy: true });
  assert.equal(busy.canSubmit || busy.canAdd || busy.canTransfer, false);
});

test("Оба регистра пакета проходят одинаковую проверку имени и целостности", async () => {
  const { code } = destination;
  const entry = { name: "документ 0123456789abcdef.txt", text: "Синтетический пример" };
  const approval = createHash("sha256").update(JSON.stringify([1, code, [[entry.name, entry.text]]])).digest("hex");
  const content = JSON.stringify({ version: 1, code, files: [entry], approval });
  for (const suffix of [".deidentified.json", ".DEIDENTIFIED.JSON"]) {
    const file = new File([content], "approved" + suffix);
    const packet = { ...state, files: [file], bound: null, destination: { ...destination, kind: "deidentified" } };
    assert.equal(isPrivatePackage(file), true);
    assert.equal(uploadSelection(packet).canSubmit, true);
    assert.equal(uploadSelection({ ...packet, expert: true }).canSubmit, false);
    assert.equal(uploadSelection({ ...packet, files: [file, ...files] }).canSubmit, false);
    assert.equal(uploadSelection({ ...state, files: [file] }).canSubmit, false);
    const result = await readPrivatePackage(code, [file]);
    assert.equal(result.approval, approval);
    assert.equal(await result.files[0].text(), entry.text);
    await assert.rejects(readPrivatePackage("OTHER", [file]));
    await assert.rejects(readPrivatePackage(code, [file, file]));
    await assert.rejects(readPrivatePackage(code, [new File([content.replace(entry.text, "Изменено")], file.name)]));
    await assert.rejects(readPrivatePackage(code, [new File([content], file.name + ".txt")]));
  }
});

const cards = ["TEST-AA", "TEST-A", "BTEST-A", "Case", "CASE"].map(code => ({
  code, aliases: [], aliases_revision: code, documents: 1, needs_review: 0, data_class: "synthetic",
}));

test("Точный код выбирает существующую карту и её ревизию, частичный требует подтверждения", () => {
  const match = resolvePatient(" test-a ", cards, false, false, "deidentified");
  assert.deepEqual(match.suggestions.map(c => c.code), ["TEST-A", "TEST-AA", "BTEST-A"]);
  assert.deepEqual(match.destination, { code: "TEST-A", existing: true, aliasesRevision: "TEST-A", kind: "synthetic" });
  const partial = resolvePatient("TEST", cards, false, false, "deidentified");
  assert.equal(partial.partial, true);
  assert.equal(partial.destination.kind, null);
  const created = resolvePatient("TEST", cards, false, false, "deidentified", "TEST");
  assert.equal(created.ready, true);
  assert.equal(created.destination.existing, false);
  assert.equal(created.destination.kind, "deidentified");
  assert.equal(resolvePatient("TEST-", cards, false, false, "deidentified", "TEST").partial, true);
});

test("Неоднозначный код, недоступная выборка и ошибочный ввод не разрешают отправку", () => {
  const mixed = resolvePatient("case", cards, false, false, "synthetic");
  assert.equal(mixed.ambiguous, true);
  assert.equal(mixed.destination.kind, null);
  assert.equal(resolvePatient("Case", cards, false, false, null).existing?.code, "Case");
  for (const code of [".", "..", "ошибка/кода", "А".repeat(129)]) {
    const invalid = resolvePatient(code, cards, false, true, null);
    assert.equal(invalid.invalidCode, true);
    assert.equal(invalid.destination.kind, null);
  }
  assert.equal(resolvePatient("TEST-A", cards, true, false, "synthetic").destination.kind, null);
  assert.equal(resolvePatient("TEST-A", undefined, false, true, null).destination.kind, null);
  assert.equal(resolvePatient("NEW", cards, false, true, "deidentified").destination.kind, "synthetic");
});
