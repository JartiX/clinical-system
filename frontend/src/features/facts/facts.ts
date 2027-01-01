import { useEffect, useRef } from "react";
import { skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { enc, http } from "../../api/client";
import { formatDate, plural } from "../../lib/format";

export const statuses = {
  unconfirmed: "На проверке",
  confirmed: "Принято",
  corrected: "Исправлено",
  rejected: "Отклонено",
};
export const colors = { unconfirmed: "orange", confirmed: "teal", corrected: "indigo", rejected: "gray" };
export const types: Record<string, string> = {
  diagnosis: "Диагноз",
  medication: "Препарат",
  symptom: "Симптом",
  event: "Событие",
  measurement: "Измерение",
};
export const authors: Record<string, string> = {
  patient: "Пациент",
  clinician: "Врач",
  informant: "Информант",
  unknown: "Неизвестно",
};
export const actions: Record<string, string> = {
  start: "Начало приёма",
  change: "Смена дозы",
  stop: "Отмена",
  taking: "Приём",
  prescribed: "Назначено",
  mention: "Упоминание",
  not_taking: "Отсутствие приёма",
};
export const methods = { rules: "Правила", model: "Модель", manual: "Вручную" };
export const eventIntents = { prescription: "План или направление", actual: "Событие состоялось", mention: "Только упоминание" };
export const medicationIntents = { actual: "Фактический приём", prescription: "Назначение", mention: "Упоминание" };
export const reviewReasons = {
  question: "В цитате задан вопрос. Ответ, подтверждающий сведения о пациенте, не найден.",
  condition: "В цитате описано условие рекомендации. Оно само по себе не подтверждает, что событие произошло.",
  heading: "Это заголовок или поле формы. Для отдельной записи нужно заполненное значение или описание события.",
  example: "В цитате приведён пример или общее пояснение. Проверьте, относится ли оно к пациенту.",
  normal: "В источнике описано обычное состояние. Проверьте, нужно ли выделять его как самостоятельный факт.",
  unrelated: "Фрагмент может относиться к другому человеку или к соседнему утверждению.",
  unsupported: "В цитате недостаточно сведений, чтобы подтвердить это утверждение.",
} as const;
export type ReviewAdvice = keyof typeof reviewReasons;
export const qualityIssues = {
  not_repeated: ["Сверить повторно", "При новом разборе факт или часть его цитат не нашлись. Прежняя запись сохранена. Проверьте её по источнику."],
  condition: ["Условие", "В тексте может быть условие рекомендации. Проверьте, описано ли само событие."],
  action: ["План или действие?", "Уточните, что описано в источнике. Направление или назначение само по себе не подтверждает выполнение."],
  denial: ["Область отрицания", "Проверьте, что именно отрицается и в какой период. Ограничение или временное улучшение меняет смысл."],
  meaning: ["Смысл фразы", "Сверьте название с полной фразой. Формулировка может приписывать источнику лишний смысл."],
  incomplete: ["Неполная формулировка", "Краткое название может терять часть смысла. Проверьте продолжение фразы и оговорки."],
  date: ["Дата события", "Сверьте дату события с цитатой. Дата документа может отличаться."],
  subject: ["О ком речь?", "Проверьте, к кому относится фраза и кто сообщил сведения."],
  author: ["Автор сведений", "Сверьте границы реплик и проверьте, кто сообщил эти сведения."],
  dose: ["Доза или единицы", "Сверьте число, единицу и принадлежность значения именно этой записи."],
} as const;
export type Decision = Exclude<keyof typeof statuses, "unconfirmed">;

export interface Fields {
  qualitative?: boolean;
  term_literal?: string;
  calculation?: string;
  fact_type: string;
  label: string;
  code: string | null;
  negated: boolean;
  date: string | null;
  author: string;
  dose?: string | null;
  strength?: string | null;
  duration_text?: string | null;
  action?: string | null;
  intake_period?: "past" | "current" | null;
  amount?: number | null;
  unit?: string | null;
  reason?: string | null;
  uncertain?: boolean;
  intent?: "actual" | "prescription" | "mention" | null;
  frequency?: string | null;
  comparator?: string | null;
  measurement_context?: string | null;
  end_date?: string | null;
  precision: string;
}

export const intakePeriods = { past: "В прошлом", current: "На момент записи", unknown: "Период не уточнён" };

export function allowsIntakePeriod(f: Partial<Fields>) {
  return f.fact_type === "medication" && f.intent === "actual" && (f.action === "taking" || f.action === "not_taking");
}

export function intakePeriodLabel(f: Partial<Fields>) {
  return allowsIntakePeriod(f) ? intakePeriods[f.intake_period ?? "unknown"] : undefined;
}

export function actionLabel(f: Partial<Fields>) {
  if (!f.action) return undefined;
  if (!allowsIntakePeriod(f)) return actions[f.action];
  const negative = f.action === "not_taking";
  if (f.intake_period === "past") return negative ? "В прошлом не принимал(а)" : "Приём в прошлом";
  if (f.intake_period === "current") return negative ? "Не принимает на момент записи" : "Принимает на момент записи";
  return actions[f.action] + " · период не уточнён";
}

export interface Fact extends Fields {
  result_status?: keyof typeof resultStatuses;
  comparisons?: { id: string; kind: Comparison["kind"]; decision?: ComparisonDecision | null }[];
  reference_status?: "above" | "below" | "within" | "unknown";
  reference_text?: string;
  reference_unit?: string;
  unit_inferred?: boolean;
  qt_ms?: number;
  heart_rate?: number;
  input_corrected?: boolean;
  term_candidate?: string;
  alias_candidate?: { phrase: string; label: string; code: string | null };
  dictionary_match?: boolean;
  negation_scope?: "affirmed" | "denied" | "frequency" | "other" | "unclear";
  model_suggestion?: Partial<Fields>;
  review_advice?: ReviewAdvice;
  model_subject?: "patient" | "other" | "unclear";
  date_origin?: string;
  batch_eligible?: boolean;
  model_limit_reason?: string;
  review_reason?: "subject" | "meaning";
  quality_issue?: keyof typeof qualityIssues;
  subject?: "patient" | "other" | "unclear";
  id: string;
  source_method: keyof typeof methods;
  status: keyof typeof statuses;
  reviewer?: string | null;
  review_note?: string | null;
  version: number;
  missing?: boolean;
  date_approximate?: boolean;
  duration_days?: number | null;
  end_precision?: string | null;
  derived?: boolean;
  sources: {
    doc_id: string;
    fragment_id: string;
    title: string;
    doc_date: string | null;
    quote: string;
    before: string;
    after: string;
    start: number;
    end: number;
  }[];
}

export const isLiteralObservation = (fact: Partial<Fields>) =>
  fact.fact_type === "measurement" && fact.qualitative === true && !!fact.term_literal && !fact.code;

export const isHypothesisEvidence = (fact: Fact) =>
  (fact.status === "confirmed" || fact.status === "corrected") && !fact.review_reason &&
  fact.sources.length > 0 && (!fact.subject || fact.subject === "patient");

export interface Draft {
  id: string;
  version: number;
  status: Decision;
  changes: Partial<Fields>;
  note?: string;
}

export function useDrafts(code: string) {
  const client = useQueryClient();
  // Кэш принадлежит вкладке и уничтожается вместе с документом при выходе из сеанса.
  const queryKey = ["factDrafts", code];
  const { data = {} } = useQuery<Record<string, Draft>>({
    queryKey,
    queryFn: skipToken,
    gcTime: Infinity,
  });
  const update = (add: Draft[], remove: string[] = []) => {
    client.setQueryData<Record<string, Draft>>(queryKey, (prev) => {
      const next = { ...prev };
      for (const id of remove) delete next[id];
      for (const item of add) next[item.id] = item;
      return next;
    });
  };
  return { data, update };
}

interface Period {
  dates_estimated?: boolean;
  start: string | null;
  end: string | null;
  start_precision: string;
  end_precision: string;
  fact_ids: string[];
}

export type MedicationCourse = Period & {
  label: string;
  code: string | null;
  periods: (Period & { dose: string | null; frequency?: string | null })[];
  reason: string | null;
  basis: "prescribed" | "actual";
};

export type CourseMode = "preliminary" | "verified";

export type MedicationCourses = Record<CourseMode, MedicationCourse[]> & {
  excluded: { fact_id: string; reason: string }[];
};

export type FailedDocument = { id: string; reason: string; processed?: number; total?: number };

interface Report {
  updated: number;
  retired: number;
  created: number;
  unchanged: number;
  documents: number;
  rejected: number;
  model_added: number;
  model_refined: number;
  model_parts: number;
  masked_parts: number;
  review_incomplete?: number;
  failed_documents: FailedDocument[];
  model_failed: number;
}
export interface Overview {
  comparing_documents?: boolean;
  facts: Fact[];
  related_groups: RelatedGroup[];
  comparisons: Comparison[];
  queued: boolean;
  courses: MedicationCourse[];
  medication_courses?: MedicationCourses;
  conflicts: { message: string; fact_ids: string[] }[];
  pending: number;
  failed: number;
  model_failed: number;
  model_available: boolean;
  model_review?: boolean;
  assistant_pending: number;
  model_route: "local" | "synthetic" | null;
  model_progress?: { processed: number; total: number } | null;
  model_plan: { id: string; title: string; date: string | null; parts: number; processed: number; total: number; failed: boolean }[];
  documents: number;
  last_run: { status: string; report: Partial<Report> } | null;
}

export interface RelatedGroup {
  fact_ids: string[];
  changes: { kind: "dose" | "frequency" | "intake" | "amount" | "polarity"; fact_ids: string[] }[];
  conflicts: { message: string; kind: string; fact_ids: string[] }[];
  gaps: { message: string; fact_ids: string[] }[];
  plan_and_actual: boolean;
  selection: { ids: string[]; task: "changes" | "discrepancies" | "clarify" } | null;
  repetitions: { id: string; decision?: ComparisonDecision | null }[];
}

export const comparisonLabels = {
  unresolved: "Неясно",
  same_event: "Одно событие",
  separate: "Разные события",
};
export type ComparisonDecision = keyof typeof comparisonLabels;
export interface Comparison {
  id: string;
  kind: "wording" | "similar";
  entries: { fact_id: string; source: number }[];
  revision?: string;
  decision?: ComparisonDecision;
  reviewer?: string;
  reviewed_at?: string;
}

export function needsComparison(group: { decision?: ComparisonDecision | null }) {
  return !group.decision || group.decision === "unresolved";
}

/** Несверенные группы образуют очередь. В архиве после пересмотра остаёмся на той же группе. */
export function afterComparison(rows: Comparison[], current: Comparison, decision: ComparisonDecision) {
  const archive = decision !== "unresolved" && !needsComparison(current);
  if (archive || decision === "unresolved") return { archive, id: current.id };
  const index = rows.indexOf(current);
  return { archive, id: rows[index + 1]?.id ?? rows[index - 1]?.id };
}

/** Сохранённое решение меняется и без изменения самих цитат. */
export function comparisonKey(group: Comparison) {
  return JSON.stringify([group.id, group.revision, group.decision, group.reviewed_at]);
}

export function dateLabel(date?: string | null, precision?: string | null) {
  if (!date || !precision || precision === "unknown") return "Без даты";
  if (precision === "year") return date.slice(0, 4);
  if (precision === "month") return date.slice(5, 7) + "." + date.slice(0, 4);
  return (precision === "day" ? "" : "около ") + formatDate(date);
}

export function factDate(f: Fact) {
  const start = dateLabel(f.date, f.precision);
  const approximate = f.date_approximate && start !== "Без даты" && !start.startsWith("около");
  return (approximate ? "около " : "") + start + (f.end_date ? " — " + dateLabel(f.end_date, f.end_precision) : "");
}

export function periodLabel(p: Period, byId: Map<string, Fact>) {
  // Общая подпись допустима только при согласии всех оснований этого отрезка.
  const periods = p.fact_ids.map(id => {
    const fact = byId.get(id);
    return fact?.action === "taking" ? intakePeriodLabel(fact) : undefined;
  });
  const prefix = periods[0] && periods.every(value => value === periods[0]) ? periods[0] + " · " : "";
  if (!p.start && !p.end) return prefix + "Даты начала и окончания не указаны";
  const boundary = (date: string | null, precision: string, fallback: string) => {
    const value = dateLabel(date, precision);
    if (value === "Без даты") return fallback;
    const approx = p.fact_ids.some((id) => {
      const f = byId.get(id);
      return f?.date === date && f?.date_approximate;
    });
    return approx && !value.startsWith("около") ? "около " + value : value;
  };
  return (
    prefix + boundary(p.start, p.start_precision, "Начало неизвестно") +
    " — " +
    boundary(p.end, p.end_precision, "окончание неизвестно")
  );
}

export function durationLabel(f: Pick<Fact, "duration_text" | "duration_days">) {
  if (f.duration_text !== undefined) return f.duration_text;
  return f.duration_days ? plural(f.duration_days, "день", "дня", "дней") : undefined;
}

export const resultStatuses = {
  pending: "Ожидается результат", not_performed: "Исследование не выполнено",
  unavailable: "Нет данных о результате", not_detected: "Не обнаружено",
};

export function summary(f: Fact) {
  return [
    ["diagnosis", "medication"].includes(f.fact_type) && f.code,
    f.fact_type === "event" && f.intent && eventIntents[f.intent],
    f.fact_type === "medication" && f.intent === "prescription" && f.action !== "prescribed" && "Назначение",
    f.fact_type === "medication" &&
      f.intent === "actual" &&
      !["taking", "not_taking"].includes(f.action ?? "") &&
      "Фактический приём",
    actionLabel(f),
    f.dose,
    f.strength && f.strength !== f.dose && `Дозировка препарата — ${f.strength}`,
    f.frequency,
    durationLabel(f),
    f.measurement_context,
    f.result_status ? resultStatuses[f.result_status] : isLiteralObservation(f) ? "Качественное наблюдение" : f.missing
      ? "Значение отсутствует"
      : f.amount != null &&
        [
          f.comparator,
          f.unit === "балл" && Number.isInteger(f.amount)
            ? plural(f.amount, "балл", "балла", "баллов")
            : [String(f.amount).replace(".", ","), f.unit].filter(Boolean).join(" "),
        ]
          .filter(Boolean)
          .join(" "),
    f.derived && "Расчётное значение",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function runSummary(status: string, report: Record<string, unknown> | null) {
  if (status === "queued") return "Обработка документов в очереди";
  if (status === "failed" && report?.reason === "route_changed") {
    return "Изменились настройки модели. Проверьте способ обработки и запустите разбор заново.";
  }
  if (status === "failed") return "Не удалось извлечь факты";
  const labels = {
    created: "Новых",
    updated: "Обновлено",
    unchanged: "Без изменений",
    rejected: "Отброшено",
    retired: "Снято с учёта",
    model_added: "Предложения модели",
    model_refined: "Уточнения",
    model_parts: "Вызовы модели",
    masked_parts: "Частей со скрытыми строками",
    hints: "Подсказки для проверки",
    model_failed: "Ошибок модели",
  };
  const totals = Object.entries(labels)
    .filter(([key]) => Number(report?.[key]) > 0)
    .map(([key, title]) => title + ": " + report?.[key]);
  if (status === "partial") totals.unshift("Обработана часть документов");
  return totals.join(" · ") || "Извлечение завершено без изменений";
}

export function useFacts(code: string) {
  const client = useQueryClient();
  const base = "/api/patients/" + enc(code);
  const refresh = () => client.invalidateQueries({ queryKey: ["patient", code] });
  const overview = useQuery({
    queryKey: ["patient", code, "facts"],
    queryFn: () => http.get<Overview>(base + "/facts"),
    refetchInterval: (query) => (query.state.data?.queued ? 1500 : false),
  });
  const queued = overview.data?.queued;
  const wasQueued = useRef(false);
  useEffect(() => {
    if (wasQueued.current && queued === false) {
      void client.invalidateQueries({ queryKey: ["patient", code, "assistant"] });
      void client.invalidateQueries({ queryKey: ["patient", code, "context-links"] });
      void client.invalidateQueries({ queryKey: ["patient", code, "history"] });
      void client.invalidateQueries({ queryKey: ["patient", code, "hypotheses"] });
      void client.invalidateQueries({ queryKey: ["patient", code, "facts", "verified"] });
    }
    wasQueued.current = !!queued;
  }, [client, code, queued]);
  const extract = useMutation({
    mutationFn: (body: { use_model: boolean; retry_only?: boolean; document_ids?: string[] }) =>
      http.post<{ job_id: string; queued: true }>(base + "/extract", { ...body, compare_fragments: body.use_model }),
    onSettled: refresh,
  });
  const review = useMutation({
    mutationFn: ({
      id,
      ...body
    }: {
      id: string;
      status: Decision;
      note?: string;
      changes?: Partial<Fields>;
      verified_context?: boolean;
    }) => http.post<{ id: string }>("/api/facts/" + enc(id) + "/review", body),
    onSettled: refresh,
  });
  return { overview, extract, review };
}

export function useVersions(id: string) {
  return useQuery({
    queryKey: ["factVersions", id],
    queryFn: () => http.get<Fact[]>("/api/facts/" + enc(id) + "/versions"),
  });
}
