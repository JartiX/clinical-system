import { Alert, Anchor, Badge, Group, Loader, Mark, Paper, Stack, Text, Title } from "@mantine/core";
import { Fragment } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { formatDate } from "../../lib/format";
import { RelatedHypotheses } from "../hypotheses/RelatedHypotheses";
import { factTerm } from "../terminology/proposalTerms";
import { TermProposal } from "../terminology/Proposal";
import {
  colors, comparisonLabels, isLiteralObservation, methods, needsComparison,
  qualityIssues, statuses, types, useVersions, type Fact, type Fields,
} from "./facts";
import { FactDetails } from "./FactDetails";
import { ReviewGuidance, type ReviewVariant } from "./ReviewGuidance";

export function Flags({ fact, outside = false }: { fact: Fact; outside?: boolean }) {
  const flag =
    fact.reference_status === "below" ? "Ниже интервала" : fact.reference_status === "above" ? "Выше интервала" : null;
  const similar = fact.comparisons?.find(needsComparison) ?? fact.comparisons?.[0];
  const literal = isLiteralObservation(fact);
  if (!outside && !fact.negated && !fact.uncertain && !fact.review_reason && !fact.review_advice && !similar && !flag && !fact.unit_inferred) return null;
  return (
    <Group component="span" gap={4}>
      {outside && <Badge color="violet" variant="light">Вне словаря</Badge>}
      {flag && (
        <Badge color="orange" variant="light">
          {flag}
        </Badge>
      )}
      {fact.unit_inferred && (
        <Badge color="orange" variant="light">
          Единица из справочника
        </Badge>
      )}
      {similar && (
        <Badge color="blue" variant="light">
          {similar.decision
            ? comparisonLabels[similar.decision]
            : similar.kind === "wording"
              ? "Совпадает текст"
              : "Похожая запись"}
        </Badge>
      )}
      {fact.negated && !literal && (
        <Badge color="blue" variant="light" tt="none">
          Отрицание
        </Badge>
      )}
      {fact.uncertain && (
        <Badge color="grape" variant="light">
          Под вопросом
        </Badge>
      )}
      {fact.review_advice ? <Badge color="orange" variant="light">Проверить основание</Badge> : fact.review_reason && (
        <Badge color="orange" variant="light">
          {fact.review_reason === "subject" ? "О ком речь?"
            : (fact.quality_issue && qualityIssues[fact.quality_issue]?.[0]) || "Сверить смысл"}
        </Badge>
      )}
    </Group>
  );
}

type Source = Fact["sources"][number];

function nearbyQuotes(sources: Source[]) {
  const groups: Source[][] = [];
  for (const source of sources) {
    const group = groups[groups.length - 1];
    const previous = group?.[group.length - 1];
    if (
      group &&
      previous &&
      previous.doc_id === source.doc_id &&
      source.start >= previous.end &&
      source.start - previous.end <= Array.from(previous.after).length
    ) {
      group.push(source);
    } else {
      groups.push([source]);
    }
  }
  return groups;
}

function SourceQuotes({ fact, code }: { fact: Fact; code: string }) {
  const path = (s: Source) => `/patients/${enc(code)}/documents/${enc(s.doc_id)}?start=${s.start}&end=${s.end}`;
  return nearbyQuotes(fact.sources).map((group, i) => {
    const first = group[0];
    const last = group[group.length - 1];
    return (
      <Paper withBorder p="sm" key={i}>
        <Group gap="xs">
          <Anchor component={Link} size="sm" to={path(first)}>
            {first.title}
            {first.doc_date && " · " + formatDate(first.doc_date)}
          </Anchor>
          {group.length > 1 && group.map((source, j) => (
            <Anchor component={Link} size="xs" key={j} to={path(source)}>
              Фрагмент {j + 1}
            </Anchor>
          ))}
        </Group>
        <Text size="sm" mt={6} style={{ whiteSpace: "pre-wrap" }}>
          {first.before}
          {group.map((source, j) => (
            <Fragment key={j}>
              {j > 0 && Array.from(group[j - 1].after).slice(0, source.start - group[j - 1].end).join("")}
              <Mark color="yellow">{source.quote}</Mark>
            </Fragment>
          ))}
          {last.after}
        </Text>
      </Paper>
    );
  });
}

export function Evidence({ fact: source, code, showRelated = true, variant, termDraft }: {
  fact: Fact;
  code: string;
  showRelated?: boolean;
  termDraft?: Fields;
  variant?: ReviewVariant;
}) {
  const fact = termDraft ? { ...source, ...termDraft } : source;
  if (termDraft && (termDraft.fact_type !== source.fact_type || termDraft.amount !== source.amount ||
    termDraft.comparator !== source.comparator || termDraft.unit !== source.unit || termDraft.negated !== source.negated ||
    termDraft.uncertain !== source.uncertain)) {
    // До сохранения старое сравнение с интервалом относится только к исходному значению.
    fact.reference_status = undefined;
    if (termDraft.fact_type !== source.fact_type) fact.reference_text = undefined;
    if (termDraft.unit !== source.unit || termDraft.fact_type !== source.fact_type) fact.unit_inferred = false;
  }
  const term = showRelated && factTerm(source, termDraft);
  const literal = isLiteralObservation(fact);
  return (
    <Stack gap="xs" style={{ overflowWrap: "anywhere" }}>
      <Group gap="xs">
        <Badge variant="light" color={colors[fact.status]}>
          {statuses[fact.status]}
        </Badge>
        <Text size="sm" c="dimmed">
          {fact.qualitative && fact.fact_type === "measurement" ? "Качественное наблюдение" : types[fact.fact_type] ?? fact.fact_type}
          {" · "}Версия {fact.version}
          {(variant?.selected !== "proposal" || fact.source_method !== "model") && " · Извлечение: " + methods[fact.source_method]}
        </Text>
        {variant?.selected === "proposal" && <Badge variant="light" color="blue" tt="none">Предложено моделью</Badge>}
        <Flags fact={fact} />
      </Group>
      <Title order={4}>{fact.label}</Title>
      <FactDetails fact={fact} source={source} />
      <ReviewGuidance fact={source} variant={variant} />
      {literal && <Text size="sm" c="dimmed">Результат записан словами. Сверьте всю формулировку, включая отрицание, если оно есть.</Text>}
      {term && <TermProposal {...term} fromFact />}
      {fact.dictionary_match && <Text size="sm" c="dimmed">Понятие из дополнений эксперта</Text>}
      {fact.review_reason && (!fact.review_advice || fact.review_reason === "subject") && fact.status !== "rejected" &&
        (!variant || fact.review_reason === "subject" || !!fact.quality_issue && !["action", "author"].includes(fact.quality_issue)) && (
        <Alert color="orange">
          {fact.review_reason === "subject"
            ? "Возможно, речь о другом человеке. Проверьте, к кому относится фраза."
            : (fact.quality_issue && qualityIssues[fact.quality_issue]?.[1]) ||
              "Проверьте, подтверждает ли цитата предложенную интерпретацию."}{" "}
          До проверки запись исключена из расчётов, курсов и противоречий.
          {fact.model_subject && fact.review_reason === "subject" && (
            <Text size="sm" mt="xs">
              {fact.model_subject === "other"
                ? "По оценке модели, речь о другом человеке. Если это так, отклоните запись."
                : fact.model_subject === "patient"
                  ? "Модель связывает слова с пациентом. Проверьте это по источнику."
                  : "Модель не смогла определить, о ком идёт речь."}
            </Text>
          )}
        </Alert>
      )}
      {fact.calculation === "bazett" && (
        <Alert color="blue" title="Расчёт по Базетту">
          QT {fact.qt_ms} мс × √({fact.heart_rate} / 60) ≈ {fact.amount} мс. Это расчёт программы по QT и ЧСС. Для
          пересчёта исправьте исходные показатели. Значение QTc из заключения хранится отдельно.
          {fact.input_corrected && <Text size="sm" fw={600} mt={6}>
            В расчёте учтена правка врача. В цитатах показан исходный текст до правки.
          </Text>}
        </Alert>
      )}
      {fact.reference_text && (
        <Text size="sm">
          Интервал в документе · {fact.reference_text}
          {fact.reference_unit &&
            !fact.reference_text.toLowerCase().includes(fact.reference_unit.toLowerCase()) &&
            " " + fact.reference_unit}
          {fact.reference_status === "within" && " · в пределах указанного интервала"}
          {fact.reference_status === "unknown" && " · сравнение неоднозначно"}
        </Text>
      )}
      {fact.reference_status === "unknown" && !fact.reference_text && !fact.qualitative && (
        <Text size="sm" c="dimmed">
          В источнике нет однозначного интервала для сравнения.
        </Text>
      )}
      {fact.fact_type === "measurement" && fact.amount != null && !fact.unit && (
        <Text size="sm" c="orange">
          Единица измерения не установлена.
        </Text>
      )}
      {!literal && fact.negation_scope === "frequency" && (
        <Text size="sm">По оценке модели, ограничение относится к частоте.</Text>
      )}
      {!literal && fact.negation_scope === "unclear" && (
        <Text size="sm">Неясно, что именно отрицается. Проверьте полную фразу.</Text>
      )}
      {fact.comparisons?.map((row, i) => (
        <Anchor
          size="sm"
          component={Link}
          key={row.id}
          to={"/patients/" + enc(code) + "/facts?comparison=" + enc(row.id)}
        >
          {needsComparison(row) ? "Сравнить записи" : "Открыть решение о повторе"}
          {fact.comparisons!.length > 1 ? " · " + (i + 1) : ""}
        </Anchor>
      ))}
      <SourceQuotes fact={fact} code={code} />
      {!fact.sources.length && (
        <Text size="sm" c="dimmed">
          Нет цитаты из документа
        </Text>
      )}
      {fact.reviewer && <Text size="sm">Проверил: {fact.reviewer}</Text>}
      {fact.review_note && (
        <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
          {fact.review_note}
        </Text>
      )}
      {showRelated && (
        <>
          {!fact.review_reason && fact.status !== "rejected" && (
            <Anchor size="sm" component={Link} to={`/patients/${enc(code)}/timeline?fact=${enc(fact.id)}`}>
              Показать на ленте
            </Anchor>
          )}
          <RelatedHypotheses code={code} factId={fact.id} verified={["confirmed", "corrected"].includes(fact.status)} />
        </>
      )}
    </Stack>
  );
}

export function Versions({ fact, code }: { fact: Fact; code: string }) {
  const { data, isLoading, error } = useVersions(fact.id);
  if (isLoading) return <Loader size="sm" />;
  if (error) return <Text c="red">{error.message}</Text>;
  return data
    ?.filter((v) => v.id !== fact.id)
    .map((v) => (
      <Paper key={v.id} bg="var(--mantine-color-default-hover)" p="sm">
        <Evidence fact={v} code={code} showRelated={false} />
      </Paper>
    ));
}
