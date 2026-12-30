import { Alert, Anchor, Badge, Button, Checkbox, Group, Loader, Mark, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { enc, http } from "../../api/client";
import { keys, useDocument } from "../../api/queries";
import { FragmentAssistant } from "../documents/FragmentAssistant";
import { actions, authors, dateLabel, eventIntents, statuses, types, type Fact } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import styles from "./Assistance.module.css";

const kinds = {
  context: "Уточнить, о ком речь",
  proposal: "Возможный факт",
  revision: "Сравнить с записью в карте",
};
const catalogNotes = {
  renamed: "В словаре изменилось название. Показана действующая формулировка.",
  recognized: "Выражение теперь есть в словаре. Проверьте соответствие по цитате.",
  alias: "У понятия новое название. Проверьте предложенный синоним.",
  removed: "Прежнего кода больше нет в словаре. Можно проверить запись без кода.",
  conflict: "Для фразы изменилось соответствие в словаре. Уточните понятие в карточке факта.",
  unit: "Единица из цитаты отличается от словарной. Сверьте значение и единицу вручную.",
};
type Decision = "add" | "patient" | "other" | "dismiss" | "manual" | "restore";
type Hint = {
  id: string;
  doc_id: string;
  fragment_id: string;
  title: string;
  quote: string;
  before: string;
  after: string;
  start: number;
  end: number;
  kind: keyof typeof kinds;
  proposal: Partial<Fact> & { fact_type: string; label: string };
  related_ids: string[];
  action: "add" | "manual" | "patient" | null;
  revision: string;
  original_label: string;
  catalog_state: keyof typeof catalogNotes | null;
};

function describe(p: Hint["proposal"]) {
  return [
    types[p.fact_type] ?? p.fact_type, p.code, p.negated && "отрицание", p.uncertain && "под вопросом",
    p.date && dateLabel(p.date, p.precision ?? "day"),
    p.fact_type === "event" && p.intent && eventIntents[p.intent],
    p.action && actions[p.action], p.dose, p.strength && `Дозировка препарата — ${p.strength}`,
    p.frequency, p.missing && "нет значения",
    p.amount != null && [p.comparator, p.amount, p.unit].filter(v => v != null).join(" "),
    p.reason,
  ].filter(Boolean).join(" · ");
}

function Recheck({ hint, code, overview, close }: {
  hint: Hint; close: () => void;
} & Pick<AssistantProps, "code" | "overview">) {
  const { data: doc, error } = useDocument(hint.doc_id, code);
  if (!doc && !error) return <Loader size="sm" />;
  const part = doc?.fragments.find(f => f.id === hint.fragment_id && f.start <= hint.start && hint.end <= f.end);
  const chars = Array.from(doc?.text ?? "");
  if (!doc || !part || error || !doc.is_current || chars.slice(hint.start, hint.end).join("") !== hint.quote) {
    return <Alert color="orange" withCloseButton onClose={close}>
      Откройте источник и выберите фразу в пределах одного актуального фрагмента.
    </Alert>;
  }
  return <FragmentAssistant doc={doc} code={code} overview={overview} close={close} focus={{
    fragment: part, text: chars.slice(part.start, part.end).join(""),
    selected: { start: hint.start, end: hint.end, quote: hint.quote },
  }} />;
}

export function Hints({ code, overview, busy, show }: AssistantProps) {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [confirmed, setConfirmed] = useState<string>();
  const [recheck, setRecheck] = useState<Hint>();
  const selected = params.get("hint");
  const base = "/patients/" + enc(code);
  const url = "/api" + base + "/assistant/hints";
  const query = useQuery({
    queryKey: [...keys.patient(code), "assistant", "hints"],
    queryFn: () => http.get<{ pending: number; hints: Hint[] }>(url),
    enabled: !busy,
  });
  const hints = query.data?.hints ?? [];
  const index = selected ? hints.findIndex(item => item.id === selected) : 0;
  const current = hints[index];
  const p = current?.proposal;
  const linked = current ? overview.facts.filter(f => current.related_ids.includes(f.id)) : [];
  const decide = useMutation({
    retry: false,
    mutationFn: ({ id, decision, revision }: { id: string; decision: Decision; revision?: string }) =>
      http.post<{ fact_id: string | null }>(url + "/" + enc(id), { decision, revision }),
    onSettled: () => client.invalidateQueries({ queryKey: keys.patient(code) }),
  });
  const select = (hint?: Hint) => {
    setConfirmed(undefined);
    setParams({ view: "assistance", ...(hint && { hint: hint.id }) }, { replace: true });
  };
  const submit = (decision: Decision) => {
    decide.mutate({ id: current.id, decision, revision: current.revision }, {
      onSuccess: () => select(hints[index + 1] ?? hints[index - 1]),
    });
  };
  const locked = busy || decide.isPending || query.isFetching || !!query.error;
  const added = decide.data?.fact_id;
  const last = decide.variables;
  const navigate = (step: number) => {
    decide.reset();
    select(hints[(index + step + hints.length) % hints.length]);
  };
  const unsure = current?.kind === "context";
  return (
    <Stack gap="sm" className={styles.hint}>
      <Group justify="space-between" gap="xs">
        <Title order={4}>Подсказки из документов</Title>
        {current && <Group gap={5}>
          {hints.length > 1 && <Button variant="default" size="compact-sm" disabled={locked}
            onClick={() => navigate(-1)}>Назад</Button>}
          <Text size="sm" c="dimmed" aria-live="polite">{index + 1} из {hints.length}</Text>
          {hints.length > 1 && <Button variant="default" size="compact-sm" disabled={locked}
            onClick={() => navigate(1)}>Далее</Button>}
        </Group>}
      </Group>
      {query.error && <Alert color="red">{query.error.message}{" "}
        <Anchor component="button" size="sm" onClick={() => query.refetch()}>Обновить</Anchor>
      </Alert>}
      {decide.error && <Alert color="red">Решение не подтверждено. {decide.error.message}</Alert>}
      {decide.isSuccess && last && <Text size="sm" role="status">
        {added ? <>Факт ждёт проверки.{" "}
          <Anchor inherit component="button" disabled={busy} onClick={() => show(added, [added])}>Открыть факт</Anchor>
        </> : last.decision === "restore" ? "Подсказка возвращена." : <>
          {last.decision === "other" ? "Сведения о другом человеке не добавлены." : "Подсказка снята. Факты в карте не изменились."}{" "}
          <Anchor inherit component="button" disabled={locked}
            onClick={() => decide.mutate({ id: last.id, decision: "restore" }, {
              onSuccess: () => setParams({ view: "assistance", hint: last.id }, { replace: true }),
            })}>Вернуть</Anchor>
        </>}
      </Text>}
      {busy || query.isLoading ? <Loader size="sm" /> : query.error ? null : <>
        {index < 0 ? !decide.isPending && <Text size="sm" c="dimmed">
          Подсказка по ссылке уже рассмотрена или источник изменился.{" "}
          {!!hints.length && <Anchor component="button" size="sm" onClick={() => select()}>
            Осталось подсказок · {hints.length}
          </Anchor>}
        </Text> : !current ? <Text size="sm" c="dimmed">
          Новых подсказок нет. Чтобы проверить пропущенную фразу, выделите её в{" "}
          <Anchor inherit component={Link} to={base + "/documents"}>документе</Anchor> и нажмите «Разобрать фрагмент».
        </Text> : <>
          <Stack gap={5}>
            <Badge color={unsure ? "orange" : "teal"} variant="light" tt="none">{kinds[current.kind]}</Badge>
            <Text fw={650} size="lg">{p.label}</Text>
            <Text size="sm">{describe(p)}</Text>
            <Text size="sm" c="dimmed">Кто сообщил — {authors[p.author ?? "unknown"]?.toLowerCase() ?? "не указано"}</Text>
            <Text size="sm">О ком речь — {p.subject === "other" ? "о другом человеке" :
              unsure ? "нужно уточнить" : "о пациенте"}</Text>
            {p.alias_candidate && <Text size="sm" c="dimmed">
              Возможный синоним понятия «{p.alias_candidate.label}». Код пока не присвоен.
            </Text>}
          </Stack>
          <Stack gap={6}>
            <Anchor size="sm" component={Link}
              to={base + "/documents/" + enc(current.doc_id) + "?start=" + current.start + "&end=" + current.end}>
              {current.title}
            </Anchor>
            <Text size="sm" className={styles.quote}>
              {current.before}<Mark>{current.quote}</Mark>{current.after}
            </Text>
          </Stack>
          {current.catalog_state && <Alert color="blue">
            {catalogNotes[current.catalog_state]}{current.original_label !== p.label && <> Раньше — «{current.original_label}».</>}
          </Alert>}
          {!!linked.length && <Stack gap={5}>
            <Text size="sm">В карте уже есть запись по этой цитате. Изменения вносите в её карточке.</Text>
            {linked.map(f => <Anchor key={f.id} component="button" size="sm" ta="left" disabled={locked}
              onClick={() => show(f.id, linked.map(x => x.id))}>
              {factTitle(f)} · {statuses[f.status]}
            </Anchor>)}
          </Stack>}
          {current.action === "patient" ? <Checkbox checked={confirmed === current.revision}
            disabled={locked} label={p.subject === "other"
              ? "Проверил источник. Вопреки подсказке речь идёт о пациенте"
              : "Сверил цитату. Речь идёт о пациенте"}
            onChange={event => setConfirmed(event.currentTarget.checked ? current.revision : undefined)} /> :
            current.action ? <Text size="sm" c="dimmed">
              Добавьте предложение в очередь, чтобы проверить или исправить его. Подтверждение факта выполняется отдельно.
            </Text> : unsure && !linked.length && <Text size="sm" c="dimmed">
              Если речь о другом человеке, отметьте это. Сведения не попадут в карту пациента.
            </Text>}
          <Group gap="xs">
            {current.action && <Button disabled={locked || (current.action === "patient" && confirmed !== current.revision)}
              onClick={() => submit(current.action!)}>
              {current.action === "manual" ? "На ручную проверку" : "Добавить на проверку"}
            </Button>}
            {unsure && <Button variant="default" disabled={locked || confirmed === current.revision}
              onClick={() => submit("other")}>О другом человеке</Button>}
            {!unsure && <Button variant="default" disabled={locked} onClick={() => submit("dismiss")}>
              {linked.length ? "Завершить сверку" : "Снять подсказку"}
            </Button>}
          </Group>
          <Group gap="xs">
            {overview.model_available && <Anchor component="button" size="sm" disabled={locked}
              onClick={() => setRecheck(current)}>Разобрать фразу заново</Anchor>}
            {unsure && <Anchor component="button" size="sm" c="dimmed" disabled={locked}
              onClick={() => submit("dismiss")}>Снять подсказку</Anchor>}
          </Group>
        </>}
      </>}
      {recheck && <Recheck key={recheck.id} code={code} overview={overview} hint={recheck} close={() => setRecheck(undefined)} />}
    </Stack>
  );
}
