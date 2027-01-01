import { formatDate, plural } from "../../lib/format";
import {
  actions, allowsIntakePeriod, authors, dateLabel, durationLabel, eventIntents, intakePeriodLabel,
  isLiteralObservation, medicationIntents, resultStatuses, type Fact,
} from "./facts";
import styles from "./FactDetails.module.css";

type Field = { label: string; value: string; note?: string };

function dateValue(date: string, precision?: string | null, approximate?: boolean) {
  const formatted = !precision || precision === "unknown" ? formatDate(date) : dateLabel(date, precision);
  return approximate && !formatted.startsWith("около") ? "около " + formatted : formatted;
}

function action(fact: Fact) {
  const label = fact.action && actions[fact.action];
  if (!fact.intent || allowsIntakePeriod(fact) || fact.action === "prescribed" || fact.action === "mention") {
    return label || (fact.intent && medicationIntents[fact.intent]);
  }
  return [medicationIntents[fact.intent], label].filter(Boolean).join(" · ");
}

export function factDetails(fact: Fact, source: Fact) {
  const fields: Field[] = [];
  const empty: string[] = [];
  function add(label: string, value?: string | null, note?: string) {
    if (value?.trim()) fields.push({ label, value, note });
    else empty.push(label.toLowerCase());
  }
  const medication = fact.fact_type === "medication";
  if (medication) {
    add("Действие", action(fact));
    add("Доза", fact.dose);
    add("Дозировка препарата", fact.strength);
    if (allowsIntakePeriod(fact)) add("Период приёма", intakePeriodLabel(fact));
    add("Режим приёма", fact.frequency);
    add("Срок по источнику", durationLabel(fact));
  } else if (fact.fact_type === "event") {
    add("Характер события", fact.intent && eventIntents[fact.intent]);
  } else if (fact.fact_type === "measurement" && !fact.qualitative) {
    const number = fact.amount;
    const value = number == null || !Number.isFinite(number) ? null :
      fact.unit === "балл" && Number.isInteger(number) ? plural(number, "балл", "балла", "баллов") :
        [String(number).replace(".", ","), fact.unit].filter(Boolean).join(" ");
    if (value) {
      add(fact.derived ? "Расчётное значение" : "Значение", [fact.comparator, value].filter(Boolean).join(" "));
    } else {
      if (fact.missing) add("Значение", "Отмечено отсутствие результата");
      else empty.push("значение");
      if (!fact.missing || fact.unit) add("Единица измерения", fact.unit);
    }
  }
  if (fact.fact_type === "measurement") {
    if (fact.measurement_context) add("Условия измерения", fact.measurement_context);
    if (fact.result_status && fact.amount == null && fact.negated === source.negated) {
      add("Результат", resultStatuses[fact.result_status]);
    }
  }
  if (fact.fact_type === "event" || fact.fact_type === "symptom") add("Частота", fact.frequency);

  // При ручной правке и переключении предложения прежнее происхождение даты не наследуется.
  const originalDate = source.date === fact.date && source.precision === fact.precision;
  const origin = originalDate && fact.date_origin === "document" ? "По дате документа" :
    originalDate && fact.date_origin === "text" ? "Из текста" : undefined;
  const precision = fact.precision === "month" ? "Точность — месяц" : fact.precision === "year" ? "Точность — год"
    : fact.precision === "unknown" ? "Точность не указана" : undefined;
  add("Дата события", fact.date && dateValue(fact.date, fact.precision, originalDate && fact.date_approximate),
    [origin, precision].filter(Boolean).join(" · "));
  if (medication || fact.end_date) {
    add("Дата окончания", fact.end_date && dateValue(fact.end_date, fact.end_date === source.end_date ? fact.end_precision : "day"));
  }
  add("Автор сведений", authors[fact.author] ?? fact.author);
  if (!isLiteralObservation(fact)) add("Код", fact.code);
  if (fact.reason) add("Причина", fact.reason);
  return { fields, empty };
}

export function FactDetails({ fact, source }: { fact: Fact; source: Fact }) {
  const { fields, empty } = factDetails(fact, source);
  return (
    <div className={styles.details}>
      <dl className={styles.grid} aria-label="Сведения о факте">
        {fields.map(({ label, value, note }) => (
          <div key={label} className={value.length > 38 ? styles.wide : undefined}>
            <dt>{label}</dt>
            <dd>{value}{note && <span className={styles.note}>{note}</span>}</dd>
          </div>
        ))}
      </dl>
      {!!empty.length && <div className={styles.empty}>Не указано в записи · {empty.join(", ")}</div>}
    </div>
  );
}
