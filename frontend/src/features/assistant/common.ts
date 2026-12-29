import { factDate, type Fact, type Overview } from "../facts/facts";

export type AssistantProps = {
  code: string;
  overview: Overview;
  busy: boolean;
  show: (id: string, ids: string[]) => void;
};

export function factTitle(fact: Fact) {
  const amount = fact.amount != null
    ? [fact.comparator, String(fact.amount).replace(".", ","), fact.unit].filter(Boolean).join(" ")
    : undefined;
  return [fact.label, fact.negated && "отрицание", fact.uncertain && "под вопросом", fact.dose, amount, factDate(fact)]
    .filter(Boolean).join(" · ");
}
