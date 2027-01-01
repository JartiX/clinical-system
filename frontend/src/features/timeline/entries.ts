import type { Summary } from "../instruments/instruments";
import type { DocumentSummary, Measurement } from "../../api/types";
import { formatDate } from "../../lib/format";
import { dateLabel, factDate, periodLabel, summary, type Fact, type Overview } from "../facts/facts";

export const lanes = {
  documents: "Документы",
  diagnosis: "Диагнозы",
  symptom: "Симптомы",
  courses: "Курсы и дозы",
  medication: "Сведения о препаратах",
  measurement: "Измерения и опросники",
  event: "События",
};
export type Lane = keyof typeof lanes;
type Course = Overview["courses"][number];
type Period = Course["periods"][number];
export type Range = { start: number; end: number };

export interface Entry {
  id: string;
  lane: Lane;
  row: string;
  label: string;
  date: string;
  range?: Range;
  approximate?: boolean;
  verified?: boolean;
  score?: number;
  scoreMax?: number;
  scaleCode?: string;
  threshold?: number;
  fact?: Fact;
  document?: DocumentSummary;
  measurement?: Measurement;
  course?: Course;
  period?: Period;
}

const day = 86400000;
export const toDay = (iso: string) => Date.parse(iso) / day;
export const toIso = (value: number) => new Date(value * day).toISOString().slice(0, 10);

// Неточная дата занимает весь известный интервал. Не достраиваем открытый курс до сегодняшнего дня.
function bounds(start: string | null, precision: string, end?: string | null, endPrecision?: string | null) {
  function boundary(iso: string | null | undefined, unit: string | null | undefined, last: boolean) {
    if (!iso || unit === "unknown") return undefined;
    const date = new Date(iso);
    if (unit === "year") date.setUTCMonth(last ? 12 : 0, last ? 0 : 1);
    if (unit === "month") date.setUTCMonth(date.getUTCMonth() + (last ? 1 : 0), last ? 0 : 1);
    if (Number.isFinite(date.getTime())) return date.getTime() / day;
  }
  const left = boundary(start, precision, false) ?? boundary(end, endPrecision, false);
  const right = boundary(end, endPrecision, true) ?? boundary(start, precision, true);
  return {
    range: left != null && right != null && right >= left ? { start: left, end: right } : undefined,
    approximate: !!((start && precision !== "day") || (end && endPrecision !== "day")),
  };
}

function scale(scales: Summary[], code: string | null, total: number | null | undefined, owner?: string) {
  // У прежних заполнений остаётся их код LOINC, даже если действующая редакция изменилась.
  const source = scales.find((s) => code && s.standard_code === code && (!owner || owner === s.code));
  const max = source?.standard_score_max;
  if (!code || !source?.standard_name || !max || total == null || !Number.isInteger(total) || total < 0 || total > max) return;
  return { row: source.standard_name, scaleCode: code, score: total, scoreMax: max,
    threshold: source.consultation_threshold ?? undefined };
}

const confirmed = (status: string) => status === "confirmed" || status === "corrected";

export function entriesFor(
  data: Overview,
  documents: DocumentSummary[],
  measurements: Measurement[],
  verifiedOnly: boolean,
  scales: Summary[],
) {
  const facts = data.facts.filter(
    (f) =>
      f.status !== "rejected" &&
      !f.review_reason &&
      (!f.subject || f.subject === "patient") &&
      (!verifiedOnly || confirmed(f.status)),
  );
  const byId = new Map(facts.map((f) => [f.id, f]));
  const entries: Entry[] = [];
  for (const document of documents) {
    if (!document.is_current || document.source_file_status === "retracted") continue;
    entries.push({
      id: document.id,
      lane: "documents",
      document,
      row: document.doc_type_label,
      label: document.title,
      date: dateLabel(document.doc_date, document.doc_date_precision),
      ...bounds(document.doc_date, document.doc_date_precision),
    });
  }
  for (const fact of facts) {
    const dates = bounds(fact.date, fact.precision, fact.end_date, fact.end_precision);
    const exact = fact.precision === "day" && !fact.date_approximate && !fact.end_date;
    const numeric = !fact.negated && !fact.uncertain && !fact.missing && (!fact.comparator || fact.comparator === "=");
    entries.push({
      id: fact.id,
      fact,
      lane: fact.fact_type as Lane,
      verified: confirmed(fact.status),
      row: fact.label,
      label: [fact.label, summary(fact)].filter(Boolean).join(" · "),
      date: factDate(fact),
      ...dates,
      approximate: dates.approximate || fact.date_approximate,
      ...(fact.fact_type === "measurement" && exact && numeric && scale(scales, fact.code, fact.amount)),
    });
  }
  for (const measurement of measurements) {
    const { value, confirmation_status: status, date } = measurement;
    if (status === "rejected" || (verifiedOnly && !confirmed(status))) continue;
    const total = measurement.can_confirm && value.complete && !value.issues.length ? value.total : null;
    const version = measurement.instrument_version ?? value.instrument_version ?? 1;
    const score = scale(scales, measurement.code, total, value.instrument);
    const suffix = !score && version > 1 ? " · версия " + version : "";
    const missing = !value.complete
      ? "Неполная анкета"
      : value.issues.length
        ? "Есть замечания"
        : "Без проверяемой суммы";
    entries.push({
      id: measurement.id,
      measurement,
      lane: "measurement",
      verified: confirmed(status),
      row: value.instrument_name + suffix + (total == null ? " · " + missing : ""),
      date: date ? formatDate(date) : "Без даты",
      ...bounds(date, "day"),
      label: [value.instrument_name, total ?? missing].join(" · ") + (version > 1 ? " · версия " + version : ""),
      ...score,
    });
  }
  for (const course of data.courses) {
    if (!course.fact_ids.length || !course.fact_ids.every((id) => byId.has(id))) continue;
    const label = course.label + (course.basis === "actual" ? " · Приём" : " · Назначение");
    const verified = course.fact_ids.every((id) => confirmed(byId.get(id)!.status));
    const id = "course-" + course.fact_ids[0];
    const add = (period?: Period, index?: number) => {
      const part = period ?? course;
      const dates = bounds(part.start, part.start_precision, part.end, part.end_precision);
      const estimated = course.dates_estimated && part.end === course.end;
      const dose = period && [period.dose, period.frequency].filter(Boolean).join(" · ");
      const row = dose ? label + " · " + dose : label;
      const date = periodLabel(part, byId);
      entries.push({
        id: period ? id + "-" + index : id,
        lane: "courses",
        course,
        period,
        verified,
        row,
        label: row,
        date: date + (estimated ? " (окончание расчётное)" : ""),
        ...dates,
        approximate: dates.approximate || estimated || date.includes("около"),
      });
    };
    add();
    course.periods.forEach(add);
  }
  return { entries, byId, index: new Map(entries.map((entry) => [entry.id, entry])) };
}

export function extent(entries: Entry[]) {
  let start = Infinity;
  let end = -Infinity;
  for (const { range } of entries) {
    if (range) {
      start = Math.min(start, range.start);
      end = Math.max(end, range.end);
    }
  }
  return start <= end ? { start, end } : undefined;
}

export function caption(e: Entry) {
  return [
    e.date,
    e.fact?.negated && e.fact.action !== "not_taking" && "Отрицание",
    e.fact?.uncertain && "Под вопросом",
    e.label,
    e.verified === false && "На проверке",
  ]
    .filter(Boolean)
    .join(" · ");
}
