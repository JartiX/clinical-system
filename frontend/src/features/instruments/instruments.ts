import { enc, http } from "../../api/client";
import { plural } from "../../lib/format";

export type Answer = { label: string; score: number | null };
export type Instrument = {
  code: string;
  name: string;
  scoring: "sum" | null;
  items: string[];
  answers: Answer[];
};
export type Version = { version: number; author: string; created_at: string | null; reason: string };
type ScaleInfo = {
  fixed_count: boolean;
  standard: boolean;
  standard_code: string | null;
  standard_name: string | null;
  standard_score_max: number | null;
  consultation_threshold: number | null;
};
export type Summary = Version & ScaleInfo & Pick<Instrument, "code" | "name" | "scoring"> & { item_count: number };
export type Detail = Version & ScaleInfo & { payload: Instrument; history: Version[] };
export type Draft = {
  payload: Instrument;
  base?: Detail;
  restore?: number;
  imported?: boolean;
  workingCopy?: { version: number; reason: string };
};

export const url = "/api/instruments";
export const detailUrl = (code: string) => url + "/" + enc(code);
export const getDetail = (code: string, version?: number) =>
  http.get<Detail>(detailUrl(code) + (version === undefined ? "" : "?version=" + version));
export const itemCount = (n: number) => plural(n, "пункт", "пункта", "пунктов");
export const scoringLabel = (value: Instrument["scoring"]) => value === "sum" ? "Сумма баллов" : "Без подсчёта";
export const answerText = (a: Answer) => a.label + (a.score === null ? "" : " · " + plural(a.score, "балл", "балла", "баллов"));

export type Change = { field: string; before?: string; after?: string };

// Сопоставляем по номеру, чтобы при перестановке пунктов были видны обе позиции.
export function differences(before: Instrument | undefined, after: Instrument) {
  const rows: Change[] = [];
  function compare(field: string, oldValue?: string, newValue?: string) {
    if (oldValue !== newValue) rows.push({ field, before: oldValue, after: newValue });
  }
  compare("Название", before?.name, after.name);
  compare("Подсчёт", before && scoringLabel(before.scoring), scoringLabel(after.scoring));
  const oldAnswers = before?.answers.map(answerText) ?? [];
  const newAnswers = after.answers.map(answerText);
  for (let i = 0; i < Math.max(oldAnswers.length, newAnswers.length); i++) {
    compare("Ответ " + (i + 1), oldAnswers[i], newAnswers[i]);
  }
  for (let i = 0; i < Math.max(before?.items.length ?? 0, after.items.length); i++) {
    compare("Пункт " + (i + 1), before?.items[i], after.items[i]);
  }
  return rows;
}
