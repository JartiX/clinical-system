import { downloadBlob } from "../../lib/download";
import type { Instrument } from "./instruments";

const format = "clinical.instrument-draft.v1";

export function saveWorkingCopy(form: Instrument, version: number, reason: string) {
  const code = /^[A-Z][A-Z0-9_]{0,63}$/.test(form.code) ? form.code : "опросник";
  const blob = new Blob([JSON.stringify({ format, version, form, reason }, null, 2)], { type: "application/json" });
  downloadBlob(blob, code + "-черновик.json");
}

function limited(value: unknown, maximum: number): value is string {
  return typeof value === "string" && value.length <= maximum && !value.includes("\0");
}

function fields(data: unknown, keys: string[]) {
  return data !== null && typeof data === "object" && !Array.isArray(data)
    && Object.keys(data).every(key => keys.includes(key));
}

/** Не переносим согласие на публикацию и не отправляем файл на сервер при чтении. */
export async function readWorkingCopy(file: File): Promise<{ form: Instrument; version: number; reason: string }> {
  if (file.size > 4 * 1024 * 1024) throw new Error("Черновик больше 4 МБ.");
  const problem = new Error("Выберите черновик опросника, скачанный в редакторе.");
  let data;
  try {
    data = JSON.parse(await file.text());
  } catch {
    throw problem;
  }
  if (!fields(data, ["format", "version", "form", "reason"]) || data.format !== format ||
    !Number.isSafeInteger(data.version) || data.version < 0 || !limited(data.reason, 500)) throw problem;
  const form = data.form;
  if (!fields(form, ["code", "name", "items", "answers", "scoring"]) ||
      !limited(form.code, 64) || !limited(form.name, 200) || ![null, "sum"].includes(form.scoring) ||
      !Array.isArray(form.items) || form.items.length < 1 || form.items.length > 500 ||
      !form.items.every((v: unknown) => limited(v, 1000)) ||
      !Array.isArray(form.answers) || form.answers.length > 100 ||
      !form.answers.every((a: Instrument["answers"][number]) =>
        fields(a, ["label", "score"]) && limited(a.label, 200) && (a.score === null || Number.isSafeInteger(a.score)))) {
    throw problem;
  }
  return { form, version: data.version, reason: data.reason };
}
