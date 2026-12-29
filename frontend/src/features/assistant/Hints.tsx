import { Alert, Anchor, Button, Group, Loader, Mark, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import { actions, authors, dateLabel, statuses, types, type Fact } from "../facts/facts";
import { factTitle, type AssistantProps } from "./common";
import styles from "./Assistance.module.css";

const kinds = {
  context: "Уточнение контекста",
  proposal: "Возможный факт",
  revision: "Предложение исправить факт",
};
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
  fact_id: string | null;
  can_add: boolean;
  catalog_changed: boolean;
};

function describe(p: Hint["proposal"]) {
  return [
    types[p.fact_type] ?? p.fact_type, p.code, p.negated && "отрицание", p.uncertain && "под вопросом",
    p.subject === "other" && "о другом человеке", p.subject === "unclear" && "неясно, о ком речь",
    p.author && authors[p.author], p.date && dateLabel(p.date, p.precision ?? "day"),
    p.action && actions[p.action], p.dose, p.frequency, p.missing && "нет значения",
    p.amount != null && [p.comparator, p.amount, p.unit].filter(v => v != null).join(" "),
    p.reason,
  ].filter(Boolean).join(" · ");
}

export function Hints({ code, overview, busy, show }: AssistantProps) {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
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
  const linked = current?.fact_id && overview.facts.find(f => f.id === current.fact_id);
  const decide = useMutation({
    retry: false,
    mutationFn: ({ id, decision }: { id: string; decision: "dismiss" | "add" }) =>
      http.post<{ fact_id: string | null }>(url + "/" + enc(id), { decision }),
    onSettled: () => client.invalidateQueries({ queryKey: keys.patient(code) }),
  });
  const select = (hint?: Hint) => {
    setParams({ view: "assistance", ...(hint && { hint: hint.id }) }, { replace: true });
  };
  const submit = (decision: "dismiss" | "add") => {
    decide.mutate({ id: current.id, decision }, {
      onSuccess: () => select(hints[index + 1] ?? hints[index - 1]),
    });
  };
  const added = decide.variables?.decision === "add" && decide.data?.fact_id;
  const locked = busy || decide.isPending || query.isFetching || !!query.error;
  return (
    <Stack gap="sm">
      <Group justify="space-between" gap="xs">
        <Title order={4}>Подсказки из документов</Title>
        {current && <Text size="sm" c="dimmed">{index + 1} из {query.data?.pending}</Text>}
      </Group>
      {query.error && <Alert color="red">{query.error.message}{" "}
        <Anchor component="button" size="sm" onClick={() => query.refetch()}>Обновить</Anchor>
      </Alert>}
      {decide.error && <Alert color="red">Решение не подтверждено. {decide.error.message}</Alert>}
      {decide.isSuccess && <Text size="sm" role="status">
        {added ? <>Факт добавлен на проверку.{" "}
          <Anchor inherit component="button" disabled={busy} onClick={() => show(added, [added])}>Открыть факт</Anchor>
        </> : "Подсказка снята с проверки."}
      </Text>}
      {busy || query.isLoading ? <Loader size="sm" /> : query.error ? null : <>
        {index < 0 ? !decide.isPending && <Text size="sm" c="dimmed">
          Подсказка по ссылке уже рассмотрена или источник изменился.{" "}
          {!!hints.length && <Anchor component="button" size="sm" onClick={() => select()}>
            Осталось подсказок · {hints.length}
          </Anchor>}
        </Text> : !current ? <Text size="sm" c="dimmed">
          Новых подсказок нет. Здесь появятся предложения модели после разбора фрагмента
          в <Anchor inherit component={Link} to={base + "/documents"}>документах</Anchor>.
        </Text> : <>
          <Stack gap={4}>
            <Text size="sm" c="dimmed">{kinds[current.kind]}</Text>
            <Text fw={600}>{current.proposal.label}</Text>
            {current.proposal.alias_candidate && <Text size="sm" c="dimmed">
              Возможный синоним понятия «{current.proposal.alias_candidate.label}». Код пока не присвоен.
            </Text>}
            <Text size="sm">{describe(current.proposal)}</Text>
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
          {linked && <Anchor component="button" size="sm" ta="left" disabled={locked}
            onClick={() => show(linked.id, [linked.id])}>
            В карте · {factTitle(linked)} · {statuses[linked.status]}
          </Anchor>}
          <Text c="dimmed" size="sm">{current.can_add
            ? "После добавления проверьте факт и сохраните решение отдельно."
            : current.catalog_changed ? "Словарь изменился. Откройте источник и повторите разбор фрагмента."
            : current.kind === "context" ? "Принадлежность пациенту не подтверждена. Эта подсказка не входит в его факты."
            : linked ? "Сверьте подсказку с цитатой. Изменения вносит врач в карточке факта."
            : "Проверьте уже внесённые записи по этому источнику."}</Text>
          <Group gap="xs" justify="space-between">
            <Group gap="xs">
              {current.can_add && <Button disabled={locked} onClick={() => submit("add")}>Добавить на проверку</Button>}
              <Button variant="default" disabled={locked} onClick={() => submit("dismiss")}>
                {current.can_add ? "Отклонить" : "Снять подсказку"}
              </Button>
            </Group>
            {hints.length > 1 && <Anchor size="sm" component="button" disabled={locked}
              onClick={() => { decide.reset(); select(hints[(Math.max(0, index) + 1) % hints.length]); }}>
              Следующая
            </Anchor>}
          </Group>
        </>}
      </>}
    </Stack>
  );
}
