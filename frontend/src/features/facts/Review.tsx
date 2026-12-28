import {
  Alert, Anchor, Badge, Button, Checkbox, Divider, Group, Loader, Mark, Paper,
  Select, SimpleGrid, Stack, Text, Textarea, TextInput, Title,
} from "@mantine/core";
import { IconCheck, IconPencil, IconX } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useUser } from "../access/session";
import { RelatedHypotheses } from "../hypotheses/RelatedHypotheses";
import { formatDate } from "../../lib/format";
import {
  actions, authors, colors, factDate, methods, statuses, summary, types, useVersions,
  type Decision, type Fact, type Fields, type useFacts, type Draft,
} from "./facts";

export function Flags({ fact }: { fact: Fact }) {
  if (!fact.negated && !fact.uncertain && !fact.review_reason) return null;
  return (
    <Group component="span" gap={4}>
      {fact.negated && <Badge color="red" variant="light">Отрицание</Badge>}
      {fact.uncertain && <Badge color="grape" variant="light">Под вопросом</Badge>}
      {fact.review_reason && <Badge color="orange" variant="light">
        {fact.review_reason === "subject" ? "О ком речь?" : "Сверить смысл"}
      </Badge>}
    </Group>
  );
}

export function Evidence({ fact, code, showRelated = true }: { fact: Fact; code: string; showRelated?: boolean }) {
  return (
    <Stack gap="xs" style={{ overflowWrap: "anywhere" }}>
      <Group gap="xs">
        <Badge variant="light" color={colors[fact.status]}>{statuses[fact.status]}</Badge>
        <Text size="sm" c="dimmed">{types[fact.fact_type] ?? fact.fact_type} · {factDate(fact)} · Версия {fact.version}</Text>
      </Group>
      <Title order={4}>{fact.label}</Title>
      <Flags fact={fact} />
      {fact.review_reason && fact.status !== "rejected" && (
        <Alert color="orange">
          {fact.review_reason === "subject"
            ? "Возможно, речь о другом человеке. Проверьте, к кому относится фраза."
            : "Проверьте, подтверждает ли цитата предложенную интерпретацию."}
          {" "}До проверки запись исключена из расчётов, курсов и противоречий.
        </Alert>
      )}
      {summary(fact) && <Text size="sm" fw={500}>{summary(fact)}</Text>}
      {fact.reason && <Text size="sm">Причина: {fact.reason}</Text>}
      <Text size="sm" c="dimmed">
        Автор сведений: {authors[fact.author] ?? fact.author} · Извлечение: {methods[fact.source_method]}
      </Text>
      {fact.sources.map((s, i) => (
        <Paper withBorder p="sm" key={i}>
          <Anchor component={Link} size="sm"
            to={`/patients/${enc(code)}/documents/${enc(s.doc_id)}?start=${s.start}&end=${s.end}`}>
            {s.title}{s.doc_date && " · " + formatDate(s.doc_date)}
          </Anchor>
          <Text size="sm" mt={6} style={{ whiteSpace: "pre-wrap" }}>
            {s.before}<Mark color="yellow">{s.quote}</Mark>{s.after}
          </Text>
        </Paper>
      ))}
      {!fact.sources.length && <Text size="sm" c="dimmed">Нет цитаты из документа</Text>}
      {fact.reviewer && <Text size="sm">Проверил: {fact.reviewer}</Text>}
      {fact.review_note && <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{fact.review_note}</Text>}
      {showRelated && <>
        {!fact.review_reason && fact.status!=="rejected" && <Anchor size="sm" component={Link} to={`/patients/${enc(code)}/timeline?fact=${enc(fact.id)}`}>
          Показать на ленте
        </Anchor>}
        <RelatedHypotheses code={code} factId={fact.id} verified={["confirmed","corrected"].includes(fact.status)} />
      </>}
    </Stack>
  );
}

function Versions({ fact, code }: { fact: Fact; code: string }) {
  const { data, isLoading, error } = useVersions(fact.id);
  if (isLoading) return <Loader size="sm" />;
  if (error) return <Text c="red">{error.message}</Text>;
  return data?.filter((v) => v.id !== fact.id).map((v) => (
    <Paper key={v.id} bg="var(--mantine-color-default-hover)" p="sm">
      <Evidence fact={v} code={code} showRelated={false} />
    </Paper>
  ));
}

const options = (values: Record<string, string>) =>
  Object.entries(values).map(([value, label]) => ({ value, label }));

function Correction({ fact, update }: { fact: Fields; update: (patch: Partial<Fields>) => void }) {
  const field = (key: "code" | "dose" | "unit" | "reason" | "date" | "end_date" | "frequency", label: string) => (
    <TextInput label={label} type={key === "date" || key === "end_date" ? "date" : "text"} value={fact[key] ?? ""}
      onChange={(e) => {
        const value = e.currentTarget.value || null;
        update(key === "date" ? { date: value, precision: value ? "day" : "unknown" } : { [key]: value });
      }} />
  );
  const changeAction = (action: string | null) => {
    if (!action) return;
    if (action === "taking" || action === "not_taking") {
      update({ action, intent: "actual", negated: action === "not_taking" });
    } else {
      const intent = action === "prescribed" ? "prescription" : action === "mention" ? "mention" :
        fact.intent === "actual" ? "actual" : "prescription";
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
      <TextInput required maxLength={250} label="Формулировка" value={fact.label}
        onChange={(e) => update({ label: e.currentTarget.value, code: null })} />
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="xs">
        <Select label="Тип факта" data={options(types)} value={fact.fact_type} allowDeselect={false}
          onChange={(value) => value && update({ fact_type: value, code: null, action: null, intent: null,
            dose: null, frequency: null, amount: null, unit: null, comparator: null })} />
        <Select label="Автор сведений" data={options(authors)} value={fact.author} allowDeselect={false}
          onChange={(value) => value && update({ author: value })} />
        <TextInput label="Код" value={fact.code ?? ""} maxLength={128}
          placeholder="По словарю при сохранении"
          onChange={(e) => update({ code: e.currentTarget.value.trim() || null })} />
        {field("date", "Дата события")}
        {fact.date && <Select label="Точность даты" allowDeselect={false} value={fact.precision}
          data={options({ day: "День", month: "Месяц", year: "Год", approximate: "Приблизительно" })}
          onChange={(value) => value && update({ precision: value })} />}
        {fact.fact_type === "medication" && <>
          <Select label="Характер записи" value={fact.intent ?? "mention"} allowDeselect={false}
            data={options({ actual: "Фактический приём", prescription: "Назначение", mention: "Упоминание" })}
            onChange={(value) => changeIntent(value as Fields["intent"])} />
          <Select label="Действие" data={options(actions)} value={fact.action ?? "mention"} allowDeselect={false}
            onChange={changeAction} />
          {field("dose", "Доза")}
          {field("frequency", "Режим приёма")}
          {field("end_date", "Дата окончания")}
        </>}
        {fact.fact_type === "measurement" && <>
          <Select label="Соотношение" value={fact.comparator ?? "="} allowDeselect={false}
            data={options({ "=": "Равно", "<": "Меньше", ">": "Больше", "≤": "Не больше", "≥": "Не меньше" })}
            onChange={(value) => update({ comparator: value === "=" ? null : value })} />
          <TextInput label="Значение" inputMode="decimal" defaultValue={fact.amount ?? ""}
            pattern="[-+]?[0-9]+([.,][0-9]+)?" title="Введите число, например 2,5"
            onChange={(e) => {
              const value = e.currentTarget.value.replace(",", ".");
              update({ amount: value ? Number(value) : null });
            }} />
          {field("unit", "Единица измерения")}
        </>}
        {field("reason", "Причина события")}
      </SimpleGrid>
      <Group>
        <Checkbox label="Отрицание" checked={fact.negated}
          onChange={(e) => {
            const negated = e.currentTarget.checked;
            if (fact.action === "taking" || fact.action === "not_taking") changeAction(negated ? "not_taking" : "taking");
            else update({ negated });
          }} />
        <Checkbox label="Под вопросом" checked={!!fact.uncertain}
          onChange={(e) => update({ uncertain: e.currentTarget.checked })} />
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
  const needsContext = !!fact.review_reason && decision !== "rejected";
  const [changes, setChanges] = useState<Partial<Fields>>(draft?.changes ?? {});
  const changed = Object.entries(changes).some(([k, v]) => v !== fact[k as keyof Fields]);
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
      {!decision ? (
        <Group gap="xs">
          <Button leftSection={<IconCheck size={16} />} onClick={() => choose("confirmed")}>Принять</Button>
          <Button variant="default" leftSection={<IconPencil size={16} />} onClick={() => choose("corrected")}>Исправить</Button>
          <Button variant="light" color="red" leftSection={<IconX size={16} />} onClick={() => choose("rejected")}>Отклонить</Button>
        </Group>
      ) : (
        <form onSubmit={(e) => {
          e.preventDefault();
          if (review.isPending) return;
          review.mutate({
            id: fact.id, status: decision, note: note.trim() || undefined,
            verified_context: needsContext && verified,
            changes: decision === "corrected" ? changes : undefined,
          }, { onSuccess: ({ id }) => saved(id) });
        }}>
          <fieldset disabled={review.isPending} inert={review.isPending} style={{padding:0, minWidth:0, border:0}}>
          <Stack gap="sm">
            {draft && <Alert color="blue">Черновик. Решение ещё не применено.</Alert>}
            {decision === "corrected" && <Correction fact={{ ...fact, ...changes }}
              update={(patch) => setChanges((prev) => ({ ...prev, ...patch }))} />}
            <Text size="sm">Проверяет: {user.login}</Text>
            {needsContext && <Checkbox required label="Сверил цитату. Сведения относятся к пациенту и переданы верно"
              checked={verified} onChange={(event) => setVerified(event.currentTarget.checked)} />}
            <Textarea label="Комментарий к решению" maxLength={2000} autosize minRows={2} value={note}
              onChange={(e) => setNote(e.currentTarget.value)} />
            {review.error && <Alert color="red">{review.error.message}</Alert>}
            <Group gap="xs">
              <Button type="submit" color={decision === "rejected" ? "red" : "indigo"}
                loading={review.isPending} disabled={(needsContext && !verified) || (decision === "corrected" &&
                  (!changed || !(changes.label ?? fact.label).trim()))}>
                {{ confirmed: "Принять факт", corrected: "Сохранить правку", rejected: "Отклонить факт" }[decision]}
              </Button>
              <Button variant="light" disabled={review.isPending || !Number.isFinite(changes.amount ?? 0)}
                onClick={() => saveDraft({ id: fact.id, version: fact.version, status: decision, changes, note })}>
                Сохранить черновик
              </Button>
              <Button variant="default" disabled={review.isPending} onClick={() => {
                if (draft) saveDraft();
                choose();
              }}>{draft ? "Удалить черновик" : "Отмена"}</Button>
            </Group>
            <Text size="xs" c="dimmed">Черновик доступен в этой вкладке до перезагрузки или выхода из системы.</Text>
          </Stack>
          </fieldset>
        </form>
      )}
    </Stack>
  );
}
