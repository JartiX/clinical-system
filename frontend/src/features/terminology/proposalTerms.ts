import type { User } from "../access/session";
import { codeFields, normalizeIcd10, terminologyUrl, type Concept, type Proposal } from "./terminology";
import { isLiteralObservation, type Fact, type Fields } from "../facts/facts";

export function termAction(role: User["role"], alias: boolean, type: string) {
  if (role === "admin") return;
  const publish = role === "expert";
  return {
    url: publish ? terminologyUrl + "/publish" : terminologyUrl,
    requiresCode: publish && !alias && type === "diagnosis",
    submit: publish ? (alias ? "Добавить синоним" : "Добавить в словарь") : "Отправить на проверку",
  };
}

export type TermDraft = {
  factType: string;
  label: string;
  code?: string | null;
  unit?: string | null;
  aliasCandidate?: Fact["alias_candidate"];
};

export function factTerm(fact: Fact, editing?: Fields): TermDraft | undefined {
  const values = editing ?? fact;
  if ((!editing && fact.status === "rejected") || isLiteralObservation(values) || values.calculation === "bazett") return;
  if (!editing && fact.status === "unconfirmed" && !fact.code && !fact.term_candidate &&
    !fact.review_advice && !fact.review_reason && !fact.model_suggestion && !fact.quality_issue) return;
  const label = !editing && fact.status === "unconfirmed" && fact.term_candidate ? fact.term_candidate : values.label;
  return {
    factType: values.fact_type, label, code: values.code,
    unit: values.fact_type === "measurement" ? values.unit : undefined,
    aliasCandidate: values.fact_type === fact.fact_type && values.label === fact.label ? fact.alias_candidate : undefined,
  };
}

// Правила сверки названий соответствуют term_key в серверном справочнике.
const key = (text: string) => text.trim().toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
export const canonicalCode = (type: string, value: string) =>
  type === "diagnosis" ? normalizeIcd10(value) : value.trim().toUpperCase();

export function externalCode(type: string, value?: string | null) {
  const code = canonicalCode(type, value ?? "");
  if (!codeFields[type]?.pattern.test(code)) return "";
  if (type === "measurement") {
    // Как в API, для LOINC проверяем и контрольную цифру.
    const digits = code.replace("-", "").split("").reverse();
    const sum = digits.reduce((total, digit, index) => {
      const n = Number(digit) * (index % 2 ? 2 : 1);
      return total + Math.floor(n / 10) + n % 10;
    }, 0);
    if (sum % 10) return "";
  }
  return code;
}

export function termIndex(terms: Concept[]) {
  const names = new Map<string, Concept>();
  const typedNames = new Map<string, Concept>();
  const codes = new Map<string, Concept>();
  const codeKey = (type: string, code: string) => type + ":" + canonicalCode(type, code);
  for (const term of terms) {
    for (const phrase of [term.label, term.original_label, ...term.aliases]) {
      if (!phrase) continue;
      names.set(key(phrase), term);
      typedNames.set(term.fact_type + ":" + key(phrase), term);
    }
    if (term.code) codes.set(codeKey(term.fact_type, term.code), term);
  }
  return ({ factType, label, code, aliasCandidate }: TermDraft) => {
    const named = typedNames.get(factType + ":" + key(label)) ?? names.get(key(label));
    const coded = code ? codes.get(codeKey(factType, code)) : undefined;
    let target = coded;
    if (!target && !code && aliasCandidate && key(aliasCandidate.phrase) === key(label)) {
      const hint = aliasCandidate.code ? codes.get(codeKey(factType, aliasCandidate.code)) : typedNames.get(factType + ":" + key(aliasCandidate.label));
      if (hint?.fact_type === factType && (aliasCandidate.code || !hint.code)) target = hint;
    }
    return { named, coded, target };
  };
}

export function pendingProposal(proposals: Proposal[], { factType, label, code }: TermDraft) {
  return proposals.find(row => row.status === "pending" && (
    key(row.alias ?? row.label) === key(label) ||
    (!row.alias && row.fact_type === factType && !!code && !!row.code &&
      canonicalCode(factType, row.code) === canonicalCode(factType, code))
  ));
}

/** Импортированные строки эксперт проверяет в контексте всей партии. */
export function canReviewProposal(row: Proposal, type: string, role: string) {
  return role === "expert" && row.status === "pending" && !row.import_id && row.fact_type === type;
}

// Не подставляем в заявку цитаты, даты или произвольные длинные описания из карты.
export function termTextError(value: string) {
  const text = value.trim().replace(/[₀-₉]/g, digit => digit.normalize("NFKC"));
  if (text.length > 120 || text.split(/\s+/).length > 10) return "Сократите формулировку до 120 символов и 10 слов.";
  if (text && (!/^[A-Za-zА-Яа-яЁё0-9 ()+/–-]+$/.test(text) || !/[A-Za-zА-Яа-яЁё]{2}/.test(text) ||
    /^[+–-]/.test(text) || /\d{4}/.test(text) || text.replace(/\D/g, "").length > 4 ||
    /(?:^|\s)(?:фио|снилс|инн|омс|паспорт[а-яё]*|телефон[а-яё]*|адрес[а-яё]*|пациент[а-яё]*|родил[а-яё]*|меня зовут|мо[её] имя)(?=\s|$)/i.test(text) ||
    /[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:вич|вна)/.test(text))) {
    return "Укажите короткий клинический термин без цитат и данных пациента.";
  }
}


// Из карточки берём только поля общего справочника. Идентификаторы, дозы и контекст остаются в карте.
export function proposalDraft(source: TermDraft): TermDraft {
  const { factType } = source;
  const code = externalCode(factType, source.code);
  const label = termTextError(source.label) || externalCode(factType, source.label) ? "" : source.label.trim();
  const unit = source.unit?.trim();
  return {
    factType, label, code,
    unit: factType === "measurement" && unit && unit.length <= 32 &&
      /^(?:[a-zа-яёµμ%°²³⁹¹^0-9/]+|мм рт\. ст\.?|усл\. ед\.?)$/i.test(unit) ? unit : undefined,
  };
}
