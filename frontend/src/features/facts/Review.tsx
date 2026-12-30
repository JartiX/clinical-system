import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Divider,
  Group,
  Loader,
  Mark,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import { IconCheck, IconPencil, IconX } from "@tabler/icons-react";
import { Fragment, useRef, useState } from "react";
import { Link, useBeforeUnload, useBlocker } from "react-router-dom";
import { enc } from "../../api/client";
import { useUser } from "../access/session";
import { TermProposal } from "../terminology/Proposal";
import { RelatedHypotheses } from "../hypotheses/RelatedHypotheses";
import { formatDate } from "../../lib/format";
import {
  actions,
  authors,
  colors,
  comparisonLabels,
  eventIntents,
  factDate,
  methods,
  needsComparison,
  qualityIssues,
  statuses,
  summary,
  types,
  useVersions,
  type Decision,
  type Fact,
  type Fields,
  type useFacts,
  type Draft,
} from "./facts";
import styles from "./FactsPage.module.css";

export function Flags({ fact }: { fact: Fact }) {
  const flag =
    fact.reference_status === "below" ? "Ниже интервала" : fact.reference_status === "above" ? "Выше интервала" : null;
  const similar = fact.comparisons?.find(needsComparison) ?? fact.comparisons?.[0];
  if (!fact.term_candidate && !fact.negated && !fact.uncertain && !fact.review_reason && !similar && !flag && !fact.unit_inferred) return null;
  return (
    <Group component="span" gap={4}>
      {fact.term_candidate && !fact.code && <Badge color="violet" variant="light">Вне словаря</Badge>}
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
      {fact.negated && (
        <Badge color="blue" variant="light" tt="none">
          Отрицание
        </Badge>
      )}
      {fact.uncertain && (
        <Badge color="grape" variant="light">
          Под вопросом
        </Badge>
      )}
      {fact.review_reason && (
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

export function Evidence({ fact, code, showRelated = true }: { fact: Fact; code: string; showRelated?: boolean }) {
  return (
    <Stack gap="xs" style={{ overflowWrap: "anywhere" }}>
      <Group gap="xs">
        <Badge variant="light" color={colors[fact.status]}>
          {statuses[fact.status]}
        </Badge>
        <Text size="sm" c="dimmed">
          {types[fact.fact_type] ?? fact.fact_type} · {factDate(fact)} · Версия {fact.version}
        </Text>
      </Group>
      <Title order={4}>{fact.label}</Title>
      <Flags fact={fact} />
      {fact.term_candidate && !fact.code && fact.status !== "rejected" && (
        <Alert color="violet" title="Выражение из источника без кода">
          Проверьте тип и смысл фразы. Решение по этой карте и публикация в общем словаре независимы.
          {fact.quality_issue && fact.status === "unconfirmed" ? (
            <Text size="sm" mt="xs">Сначала проверьте формулировку в карте. Затем её можно предложить для словаря.</Text>
          ) : fact.review_reason === "subject" || (fact.subject && fact.subject !== "patient") ? (
            <Text size="sm" mt="xs">Сначала проверьте, о ком говорится в тексте.</Text>
          ) : showRelated && (
            <Group mt="xs">
              <TermProposal factType={fact.fact_type} label={fact.status === "corrected" ? fact.label : fact.term_candidate} unit={fact.unit}
                aliasCandidate={fact.alias_candidate} />
              <Anchor component={Link} to="/terminology" size="sm">Открыть словарь</Anchor>
            </Group>
          )}
        </Alert>
      )}
      {fact.dictionary_match && <Text size="sm" c="dimmed">Понятие из дополнений эксперта</Text>}
      {fact.review_reason && fact.status !== "rejected" && (
        <Alert color="orange">
          {fact.review_reason === "subject"
            ? "Возможно, речь о другом человеке. Проверьте, к кому относится фраза."
            : (fact.quality_issue && qualityIssues[fact.quality_issue]?.[1]) ||
              "Проверьте, подтверждает ли цитата предложенную интерпретацию."}{" "}
          До проверки запись исключена из расчётов, курсов и противоречий.
          {fact.model_subject && (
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
      {summary(fact) && (
        <Text size="sm" fw={500}>
          {summary(fact)}
        </Text>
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
      {fact.reference_status === "unknown" && !fact.reference_text && (
        <Text size="sm" c="dimmed">
          В источнике нет однозначного интервала для сравнения.
        </Text>
      )}
      {fact.fact_type === "measurement" && fact.amount != null && !fact.unit && (
        <Text size="sm" c="orange">
          Единица измерения не установлена.
        </Text>
      )}
      {fact.negation_scope === "frequency" && (
        <Text size="sm">По оценке модели, ограничение относится к частоте.</Text>
      )}
      {fact.negation_scope === "unclear" && (
        <Text size="sm">Неясно, что именно отрицается. Проверьте полную фразу.</Text>
      )}
      {fact.model_suggestion && (
        <Alert color="blue" title="Уточнение модели · требуется проверка">
          {[
            fact.model_suggestion.label && `Формулировка «${fact.model_suggestion.label}»`,
            fact.fact_type === "event" && fact.model_suggestion.intent && eventIntents[fact.model_suggestion.intent],
            fact.model_suggestion.negated === undefined
              ? null
              : fact.model_suggestion.negated ? "Модель считает, что факт отрицается" : "Модель считает, что факт утверждается",
            fact.model_suggestion.action && actions[fact.model_suggestion.action],
            fact.model_suggestion.dose,
            fact.model_suggestion.frequency,
            fact.model_suggestion.reason,
            fact.model_suggestion.date && factDate({ ...fact, ...fact.model_suggestion }),
          ]
            .filter(Boolean)
            .join(" · ")}
          <Text size="xs" mt={4}>
            «Принять» оставит исходный факт без уточнений. Чтобы применить их, откройте предложенную правку.
          </Text>
        </Alert>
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
      {fact.reason && <Text size="sm">Причина: {fact.reason}</Text>}
      <Text size="sm" c="dimmed">
        Автор сведений: {authors[fact.author] ?? fact.author} · Извлечение: {methods[fact.source_method]}
      </Text>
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

function Versions({ fact, code }: { fact: Fact; code: string }) {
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

const options = (values: Record<string, string>) => Object.entries(values).map(([value, label]) => ({ value, label }));

function Correction({ fact, original, update }: { fact: Fields; original: Fields; update: (patch: Partial<Fields>) => void }) {
  const field = (key: "code" | "dose" | "unit" | "reason" | "date" | "end_date" | "frequency", label: string) => (
    <TextInput
      label={label}
      type={key === "date" || key === "end_date" ? "date" : "text"}
      value={fact[key] ?? ""}
      onChange={(e) => {
        const value = e.currentTarget.value || null;
        if (key !== "date") return update({ [key]: value });
        const precision = fact.precision !== "unknown" ? fact.precision
          : original.date && original.precision !== "unknown" ? original.precision : "day";
        update({ date: value, precision: value ? precision : "unknown" });
      }}
    />
  );
  const changeAction = (action: string | null) => {
    if (!action) return;
    if (action === "taking" || action === "not_taking") {
      update({ action, intent: "actual", negated: action === "not_taking" });
    } else {
      const intent =
        action === "prescribed"
          ? "prescription"
          : action === "mention"
            ? "mention"
            : fact.intent === "actual"
              ? "actual"
              : "prescription";
      update({ action, intent, negated: false });
    }
  };
  const changeIntent = (intent: Fields["intent"]) => {
    if (!intent) return;
    if (intent === "mention") return changeAction("mention");
    if (!fact.action || ["taking", "not_taking", "prescribed", "mention"].includes(fact.action)) {
      changeAction(intent === "prescription" ? "prescribed" : "taking");
    } else update({ intent });
  };
  return (
    <Stack gap="xs">
      <TextInput
        required
        maxLength={250}
        label="Формулировка"
        value={fact.label}
        onChange={event => {
          const label = event.currentTarget.value;
          update({ label, code: label.trim() === original.label && fact.fact_type === original.fact_type ? original.code : null });
        }}
      />
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="xs">
        <Select
          label="Тип факта"
          data={options(types)}
          value={fact.fact_type}
          allowDeselect={false}
          onChange={(value) => {
            if (!value || value === fact.fact_type) return;
            const reset = value === original.fact_type;
            update({
              fact_type: value,
              code: reset && fact.label.trim() === original.label ? original.code : null,
              action: reset ? original.action : null,
              intent: reset ? original.intent : null,
              dose: reset ? original.dose : null,
              frequency: reset ? original.frequency : null,
              amount: reset ? original.amount : null,
              unit: reset ? original.unit : null,
              comparator: reset ? original.comparator : null,
            });
          }}
        />
        <Select
          label="Автор сведений"
          data={options(authors)}
          value={fact.author}
          allowDeselect={false}
          onChange={(value) => value && update({ author: value })}
        />
        <TextInput
          label="Код"
          value={fact.code ?? ""}
          maxLength={128}
          placeholder="По словарю при сохранении"
          onChange={(e) => update({ code: e.currentTarget.value.trim() || null })}
        />
        {field("date", "Дата события")}
        {fact.date && (
          <Select
            label="Точность даты"
            allowDeselect={false}
            value={fact.precision}
            data={options({ day: "День", month: "Месяц", year: "Год", approximate: "Приблизительно" })}
            onChange={(value) => value && update({ precision: value })}
          />
        )}
        {fact.fact_type === "medication" && (
          <>
            <Select
              label="Характер записи"
              value={fact.intent ?? "mention"}
              allowDeselect={false}
              data={options({ actual: "Фактический приём", prescription: "Назначение", mention: "Упоминание" })}
              onChange={(value) => changeIntent(value as Fields["intent"])}
            />
            <Select
              label="Действие"
              data={options(actions)}
              value={fact.action ?? "mention"}
              allowDeselect={false}
              onChange={changeAction}
            />
            {field("dose", "Доза")}
            {field("frequency", "Режим приёма")}
            {field("end_date", "Дата окончания")}
          </>
        )}
        {fact.fact_type === "event" && <Select
          label="Характер события"
          placeholder="Уточнить по источнику"
          data={options(eventIntents)}
          value={fact.intent ?? null}
          clearable
          onChange={value => update({ intent: value as Fields["intent"] })}
        />}
        {["symptom", "event"].includes(fact.fact_type) && field("frequency", "Частота по источнику")}
        {fact.fact_type === "measurement" && !fact.qualitative && (
          <>
            <Select
              label="Соотношение"
              value={fact.comparator ?? "="}
              allowDeselect={false}
              data={options({ "=": "Равно", "<": "Меньше", ">": "Больше", "≤": "Не больше", "≥": "Не меньше" })}
              onChange={(value) => update({ comparator: value === "=" ? null : value })}
            />
            <TextInput
              label="Значение"
              inputMode="decimal"
              defaultValue={fact.amount ?? ""}
              pattern="[-+]?[0-9]+([.,][0-9]+)?"
              title="Введите число, например 2,5"
              onChange={(e) => {
                const value = e.currentTarget.value.replace(",", ".");
                update({ amount: value ? Number(value) : null });
              }}
            />
            {field("unit", "Единица измерения")}
          </>
        )}
        {field("reason", "Причина события")}
      </SimpleGrid>
      <Group>
        <Checkbox
          label="Отрицание"
          checked={fact.negated}
          onChange={(e) => {
            const negated = e.currentTarget.checked;
            if (fact.action === "taking" || fact.action === "not_taking")
              changeAction(negated ? "not_taking" : "taking");
            else update({ negated });
          }}
        />
        <Checkbox
          label="Под вопросом"
          checked={!!fact.uncertain}
          onChange={(e) => update({ uncertain: e.currentTarget.checked })}
        />
      </Group>
    </Stack>
  );
}

interface Props {
  code: string;
  fact: Fact;
  review: ReturnType<typeof useFacts>["review"];
  saved: (id: string) => void;
  draft?: Draft;
  saveDraft: (draft?: Draft) => void;
}

export function Review({ code, fact, review, saved, draft, saveDraft }: Props) {
  const user = useUser();
  const [versions, setVersions] = useState(false);
  const [decision, setDecision] = useState<Decision | undefined>(draft?.status);
  const [note, setNote] = useState(draft?.note ?? "");
  const [verified, setVerified] = useState(false);
  const reviewed = fact.status !== "unconfirmed";
  const [revising, setRevising] = useState(!!draft);
  const needsContext = !!fact.review_reason && decision !== "rejected";
  const [changes, setChanges] = useState<Partial<Fields>>(draft?.changes ?? {});
  const normalize = (value: unknown) => typeof value === "string" ? value.trim() || null : value ?? null;
  const changed = Object.entries(changes).some(([k, v]) => normalize(v) !== normalize(fact[k as keyof Fields]));
  const emptyCorrection = decision === "corrected" && (!changed || !(changes.label ?? fact.label).trim()
    || !Number.isFinite(changes.amount ?? 0));
  const sending = useRef(false);
  const dirty = !sending.current && !!decision && (note !== (draft?.note ?? "")
    || [...new Set([...Object.keys(changes), ...Object.keys(draft?.changes ?? {})])].some(key => {
      const field = key as keyof Fields;
      const before = draft?.changes && field in draft.changes ? draft.changes[field] : fact[field];
      return normalize(field in changes ? changes[field] : fact[field]) !== normalize(before);
    }));
  const leave = () => !dirty || window.confirm("Закрыть без сохранения введённых изменений? Чтобы вернуться к ним позже, сохраните черновик.");
  useBlocker(() => !sending.current && (review.isPending || !leave()));
  useBeforeUnload(event => {
    if (dirty || review.isPending) event.preventDefault();
  });
  const choose = (value?: Decision) => {
    review.reset();
    setChanges({});
    setVerified(false);
    setNote("");
    setDecision(value);
  };
  return (
    <Stack gap="sm">
      <Evidence code={code} fact={fact} />
      {fact.version > 1 && (
        <Anchor component="button" size="sm" ta="left" onClick={() => setVersions(!versions)}>
          {versions ? "Скрыть прежние версии" : "Сравнить с прежними версиями"}
        </Anchor>
      )}
      {versions && <Versions fact={fact} code={code} />}
      <Divider />
      {reviewed && !revising && !decision ? (
        <Group justify="space-between" gap="xs">
          <Text size="sm" c="dimmed">
            {fact.status === "rejected" ? "Факт отклонён." : "Проверка завершена."}
          </Text>
          <Button variant="default" onClick={() => setRevising(true)}>Пересмотреть решение</Button>
        </Group>
      ) : !decision ? (
        <Group gap="xs" className={styles.decisions}>
          {(!reviewed || fact.status === "rejected") && (
            <Button leftSection={<IconCheck size={16} />} onClick={() => choose("confirmed")}>
              {reviewed ? "Вернуть и принять" : "Принять"}
            </Button>
          )}
          {fact.calculation !== "bazett" && (
            <Button variant="default" leftSection={<IconPencil size={16} />} onClick={() => choose("corrected")}>
              Исправить
            </Button>
          )}
          {fact.model_suggestion && (
            <Button
              variant="light"
              onClick={() => {
                choose("corrected");
                setChanges(fact.model_suggestion!);
              }}
            >
              Открыть предложенную правку
            </Button>
          )}
          {fact.status !== "rejected" && <Button variant="light" color="red" leftSection={<IconX size={16} />} onClick={() => choose("rejected")}>
            Отклонить
          </Button>}
          {reviewed && <Button variant="subtle" onClick={() => setRevising(false)}>Отмена</Button>}
        </Group>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (review.isPending || emptyCorrection || (needsContext && !verified)) return;
            review.mutate(
              {
                id: fact.id,
                status: decision,
                note: note.trim() || undefined,
                verified_context: needsContext && verified,
                changes: decision === "corrected" ? changes : undefined,
              },
              { onSuccess: ({ id }) => { sending.current = true; saved(id); } },
            );
          }}
        >
          <fieldset disabled={review.isPending} inert={review.isPending} style={{ padding: 0, minWidth: 0, border: 0 }}>
            <Stack gap="sm">
              {draft && <Alert color="blue">Черновик. Решение ещё не применено.</Alert>}
              {decision === "corrected" && (
                <Correction
                  fact={{ ...fact, ...changes }}
                  original={fact}
                  update={(patch) => setChanges((prev) => ({ ...prev, ...patch }))}
                />
              )}
              {decision === "corrected" && !changed && <Text c="dimmed" size="sm">
                Измените хотя бы одно поле факта, чтобы сохранить правку.
              </Text>}
              <Text size="sm">Проверяет: {user.login}</Text>
              {needsContext && (
                <Checkbox
                  required
                  label="Сверил цитату. Сведения относятся к пациенту и переданы верно"
                  checked={verified}
                  onChange={(event) => setVerified(event.currentTarget.checked)}
                />
              )}
              <Textarea
                label="Комментарий к решению"
                maxLength={2000}
                autosize
                minRows={2}
                value={note}
                onChange={(e) => setNote(e.currentTarget.value)}
              />
              {review.error && <Alert color="red">{review.error.message}</Alert>}
              <Group gap="xs">
                <Button
                  type="submit"
                  color={decision === "rejected" ? "red" : "indigo"}
                  loading={review.isPending}
                  disabled={
                    (needsContext && !verified) ||
                    emptyCorrection
                  }
                >
                  {{ confirmed: "Принять факт", corrected: "Сохранить правку", rejected: "Отклонить факт" }[decision]}
                </Button>
                <Button
                  variant="light"
                  disabled={review.isPending || emptyCorrection}
                  onClick={() => {
                    sending.current = true;
                    saveDraft({ id: fact.id, version: fact.version, status: decision, changes, note });
                  }}
                >
                  Сохранить черновик
                </Button>
                <Button
                  variant="default"
                  disabled={review.isPending}
                  onClick={() => {
                    if (draft && !window.confirm("Удалить сохранённый черновик этого решения?")) return;
                    if (!draft && !leave()) return;
                    if (draft) saveDraft();
                    choose();
                    setRevising(false);
                  }}
                >
                  {draft ? "Удалить черновик" : "Отмена"}
                </Button>
              </Group>
              <Text size="xs" c="dimmed">
                Черновик доступен в этой вкладке до перезагрузки или выхода из системы.
              </Text>
            </Stack>
          </fieldset>
        </form>
      )}
    </Stack>
  );
}
