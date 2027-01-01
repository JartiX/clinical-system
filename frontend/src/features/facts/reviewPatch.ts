import {
  actions, allowsIntakePeriod, authors, dateLabel, durationLabel, eventIntents, intakePeriodLabel,
  isLiteralObservation, medicationIntents, type Fact, type Fields,
} from "./facts";

type Proposed = Partial<Fact>;
type Change = { field: string; before: string; after: string };
const supported = new Set(["author", "label", "action", "intent", "intake_period", "dose", "strength", "duration_text", "frequency", "negated", "uncertain", "date", "precision", "reason"]);

// Согласованные значения показываем до переноса. Скрытых изменений при сохранении быть не должно.
function medicationPatch(fact: Proposed, patch: Partial<Fields>) {
  const intent = patch.intent ?? fact.intent;
  const action = patch.action ?? fact.action ?? "mention";
  const negative = patch.negated ?? fact.negated;
  if (patch.intent && !patch.action) {
    if (intent === "mention") patch.action = "mention";
    else if (["taking", "not_taking", "prescribed", "mention"].includes(action)) {
      patch.action = intent === "prescription" ? "prescribed" : negative ? "not_taking" : "taking";
    }
  }
  if (!patch.action && patch.negated !== undefined && ["taking", "not_taking"].includes(action)) {
    patch.action = patch.negated ? "not_taking" : "taking";
  }
  if (patch.action) {
    const required = { taking: "actual", not_taking: "actual", prescribed: "prescription", mention: "mention" } as const;
    const kind = required[patch.action as keyof typeof required];
    if (kind && patch.intent && kind !== patch.intent) return false;
    if (kind) patch.intent = kind;
    if (patch.action === "taking" || patch.action === "not_taking") {
      const expected = patch.action === "not_taking";
      if (patch.negated !== undefined && patch.negated !== expected) return false;
      patch.negated = expected;
    }
  }
  if (!allowsIntakePeriod({ ...fact, ...patch })) {
    if (patch.intake_period != null) return false;
    if (fact.intake_period) patch.intake_period = null;
  }
  return patch.intake_period == null || patch.intake_period === "past" || patch.intake_period === "current";
}

export function reviewPatch(fact: Proposed) {
  const patch: Partial<Fields> = Object.fromEntries(
    Object.entries(fact.model_suggestion ?? {}).filter(([field]) => supported.has(field)),
  );
  const rows: Change[] = [];
  if (fact.review_advice || !fact.model_suggestion) return { patch: {}, rows, valid: false };
  if (isLiteralObservation(fact)) delete patch.negated;
  if (patch.date !== undefined && patch.date !== fact.date && !patch.precision) {
    patch.precision = patch.date ? "day" : "unknown";
  }
  if (patch.label && patch.label !== fact.label && fact.code) {
    patch.code = fact.qualitative ? fact.code : null;
  }
  const valid = Object.keys(fact.model_suggestion).every(field => supported.has(field)) &&
    (fact.fact_type === "medication" ? medicationPatch(fact, patch) :
      !patch.action && !patch.dose && !patch.strength && !patch.duration_text &&
        patch.intake_period == null && (!patch.intent || fact.fact_type === "event"));
  if (patch.intake_period === "past" && fact.date_origin === "document" && !patch.date) {
    patch.date = null;
    patch.precision = "unknown";
  }
  const next = { ...fact, ...patch };
  const intents = fact.fact_type === "medication" ? medicationIntents : eventIntents;
  const add = (field: string, before?: string | null, after?: string | null) => {
    if ((before || "") === (after || "")) return;
    rows.push({ field, before: before || "Не указано", after: after || "Не указано" });
  };
  add("Формулировка", fact.label, next.label);
  if (fact.code && patch.code === null) add("Код", fact.code, "Подбор по словарю при сохранении");
  add("Автор сведений", authors[fact.author ?? "unknown"], authors[next.author ?? "unknown"]);
  add(fact.fact_type === "event" ? "Характер события" : "Характер записи", fact.intent && intents[fact.intent], next.intent && intents[next.intent]);
  add("Действие", fact.action && actions[fact.action], next.action && actions[next.action]);
  if (allowsIntakePeriod(fact) || allowsIntakePeriod(next)) {
    add("Период приёма", intakePeriodLabel(fact) ?? "Не применимо", intakePeriodLabel(next) ?? "Не применимо");
  }
  const polarity = (f: Proposed) => f.negated ? "Есть отрицание" : "Без отрицания";
  const certainty = (f: Proposed) => f.uncertain ? "Под вопросом" : "Без отметки о сомнении";
  add("Отрицание", polarity(fact), polarity(next));
  add("Определённость", certainty(fact), certainty(next));
  add("Доза", fact.dose, next.dose);
  add("Дозировка препарата", fact.strength, next.strength);
  add("Срок по источнику", durationLabel(fact), durationLabel(next));
  add(fact.fact_type === "medication" ? "Режим приёма" : "Частота", fact.frequency, next.frequency);
  add("Дата события", dateLabel(fact.date, fact.precision), dateLabel(next.date, next.precision));
  add("Причина", fact.reason, next.reason);
  return { patch, rows, valid };
}

export function proposedFact(fact: Fact): Fact | undefined {
  if (fact.status !== "unconfirmed" || !fact.model_suggestion || fact.calculation === "bazett") return;
  const { patch, rows, valid } = reviewPatch(fact);
  if (valid && rows.length) return { ...fact, ...patch };
}
