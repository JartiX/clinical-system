import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Mark,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc, http } from "../../api/client";
import { formatDate, formatDateTime, plural } from "../../lib/format";
import {
  authors,
  colors,
  comparisonLabels,
  factDate,
  needsComparison,
  statuses,
  summary,
  type Comparison,
  type ComparisonDecision,
  type Fact,
} from "./facts";
import styles from "./FactsPage.module.css";

const assessment = {
  retrospective: "Модель предлагает проверить отсылку к прежней записи.",
  new_observation: "Модель предлагает проверить, есть ли указание на новое наблюдение.",
  unclear: "По этим фрагментам модель не смогла различить события.",
};
type Advice = { error?: string; assessment?: keyof typeof assessment; first?: string; second?: string };

type Props = {
  code: string;
  groups: Comparison[];
  byId: Map<string, Fact>;
  show: (id: string, ids: string[]) => void;
  model: boolean;
  active?: string | null;
  select: (id?: string) => void;
  busy: boolean;
};

export function Comparisons({ groups, active, select, ...props }: Props) {
  const [archive, setArchive] = useState(false);
  const [notice, setNotice] = useState<string>();
  const focused = groups.find(g => g.id === active);
  const completed = focused ? !needsComparison(focused) : archive;
  const rows = groups.filter(g => needsComparison(g) !== completed);
  const current = rows.find((g) => g.id === active) ?? rows[0];
  const count = groups.filter(needsComparison).length;
  const visited = groups.length - count;
  const switchList = (next: boolean) => {
    setNotice(undefined);
    setArchive(next);
    select();
  };
  const finish = (decision: ComparisonDecision) => {
    const pending = decision === "unresolved";
    const outcome = pending ? "Группа остаётся на сверке." :
      completed ? "Решение обновлено." : "Группа перенесена в «Сверенные».";
    setNotice("Сохранено · " + comparisonLabels[decision] + ". " + outcome);
    if (pending) {
      setArchive(false);
      select(current.id);
    } else {
      setArchive(completed);
      const index = rows.indexOf(current);
      select(completed ? current.id : rows[index + 1]?.id ?? rows[index - 1]?.id);
    }
  };
  return (
    <Stack gap="sm">
      <Text size="sm" c="dimmed">
        Сверьте, описывают ли записи одно событие. Все цитаты сохранятся. Каждый факт проверяется отдельно.
      </Text>
      {!groups.length ? (
        <Text size="sm">Нет похожих записей для сравнения.</Text>
      ) : (
        <>
          <Group gap="xs" className={styles.comparisonTabs}>
            <Button size="sm" aria-pressed={!completed} variant={!completed ? "filled" : "default"} onClick={() => switchList(false)}>
              Требуют сверки · {count}
            </Button>
            <Button size="sm" aria-pressed={completed} variant={completed ? "filled" : "default"} onClick={() => switchList(true)}>
              Сверенные · {visited}
            </Button>
          </Group>
          {notice && <Text size="sm" role="status" c="var(--accent)">{notice}</Text>}
          {current ? (
            <div className={rows.length > 1 ? styles.comparisonGrid : undefined}>
              {rows.length > 1 && <Stack gap={4} style={{ maxHeight: "45vh", overflowY: "auto", minWidth: 0 }}>
                {rows.map((g) => {
                  const item = props.byId.get(g.entries[0].fact_id)!;
                  return (
                    <Paper
                      key={g.id}
                      component="button"
                      type="button"
                      withBorder
                      p="sm"
                      ta="left"
                      aria-pressed={g === current}
                      bg={g === current ? "var(--mantine-primary-color-light)" : undefined}
                      style={{ cursor: "pointer", color: "inherit", overflowWrap: "anywhere" }}
                      onClick={() => { setNotice(undefined); select(g.id); }}
                    >
                      <Text fw={600} size="sm">
                        {item.label} · {g.entries.length}
                      </Text>
                      {summary(item) && <Text size="sm">{summary(item)}</Text>}
                      <Text size="xs" c="dimmed">
                        {g.decision
                          ? comparisonLabels[g.decision]
                          : g.kind === "wording"
                            ? "Совпадает текст"
                            : "Похожая формулировка"}
                      </Text>
                    </Paper>
                  );
                })}
              </Stack>}
              <ComparisonDetail key={current.id + (current.revision ?? "")} group={current} finish={finish} {...props} />
            </div>
          ) : (
            <Paper withBorder p="md" role="status">
              <Text fw={600}>{completed ? "Сверенных групп пока нет" : "Все группы сверены"}</Text>
              <Text size="sm" c="dimmed" mt={4}>{completed
                ? "После выбора «Одно событие» или «Разные события» группа появится здесь."
                : "Сохранённые решения можно открыть и пересмотреть в разделе «Сверенные»."}</Text>
              {!completed && <Button mt="sm" variant="light" onClick={() => switchList(true)}>Открыть сверенные группы</Button>}
            </Paper>
          )}
        </>
      )}
    </Stack>
  );
}

function ComparisonDetail({
  code,
  group,
  byId,
  model,
  busy,
  show,
  finish,
}: Omit<Props, "groups" | "active" | "select"> & { group: Comparison; finish: (value: ComparisonDecision) => void }) {
  const client = useQueryClient();
  const [left, setLeft] = useState(0);
  const [right, setRight] = useState(1);
  const base = "/api/patients/" + enc(code);
  const target = { group_id: group.id, revision: group.revision ?? null };
  const [revising, setRevising] = useState(false);
  const source = (i: number) => {
    const row = group.entries[i];
    const fact = byId.get(row.fact_id)!;
    return { fact, src: fact.sources[row.source] };
  };
  const options = group.entries.map((_, i) => ({
    label: i + 1 + " · " + (source(i).src.doc_date ? formatDate(source(i).src.doc_date) : "Без даты"),
    value: String(i),
  }));
  const refresh = () => client.invalidateQueries({ queryKey: ["patient", code] });
  const save = useMutation({
    mutationFn: (decision: ComparisonDecision) => http.post(base + "/comparisons/review", { ...target, decision }),
    onSuccess: () => { void refresh(); },
  });
  const advice = useMutation({
    mutationFn: () => http.post<Advice>(base + "/comparisons/assist", { ...target, left, right }),
    onSettled: () => client.invalidateQueries({ queryKey: ["patient", code, "history"] }),
  });
  const disabled = save.isPending || busy || advice.isPending;
  const ids = Array.from(new Set(group.entries.map((r) => r.fact_id)));
  const [seen, setSeen] = useState(new Set([0, 1]));
  const showEntry = (i: number, side: number) => {
    const { fact, src } = source(i);
    const set = side === 0 ? setLeft : setRight;
    return (
      <Paper key={side} p="sm" withBorder style={{ minWidth: 0 }}>
        <Stack gap="xs">
          {group.entries.length === 2 ? (
            <Text size="sm" fw={600}>{side === 0 ? "Первая запись" : "Вторая запись"} · {src.doc_date ? formatDate(src.doc_date) : "Без даты"}</Text>
          ) : <Select
            label={side === 0 ? "Первая запись" : "Вторая запись"}
            value={String(i)}
            data={options.map((o) => ({ ...o, disabled: Number(o.value) === (side === 0 ? right : left) }))}
            disabled={disabled}
            allowDeselect={false}
            onChange={(v) => {
              if (v !== null) {
                set(Number(v));
                setSeen((prev) => new Set([...prev, Number(v)]));
                advice.reset();
              }
            }}
          />}
          <Anchor
            size="sm"
            component={Link}
            to={"/patients/" + enc(code) + "/documents/" + enc(src.doc_id) + "?start=" + src.start + "&end=" + src.end}
          >
            {src.title}
          </Anchor>
          <Text size="xs" c="dimmed">
            {authors[fact.author]} · {factDate(fact)}
            {fact.date_origin === "document" && " по документу"}
          </Text>
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {src.before}
            <Mark color="yellow">{src.quote}</Mark>
            {src.after}
          </Text>
          <Group justify="space-between" gap="xs">
            <Badge variant="light" color={colors[fact.status]} tt="none">Факт · {statuses[fact.status]}</Badge>
            <Button size="sm" variant={fact.status === "unconfirmed" ? "light" : "default"}
              disabled={disabled} onClick={() => show(fact.id, ids)}>
              {fact.status === "unconfirmed" ? "Проверить факт" : "Открыть факт"}
            </Button>
          </Group>
        </Stack>
      </Paper>
    );
  };
  const count = group.entries.length;
  return (
    <Stack gap="sm" miw={0}>
      <Group gap="xs">
        <Title order={4}>{source(0).fact.label}</Title>
        <Badge color="blue" variant="light" tt="none">
          {group.kind === "wording" ? "Совпадает текст" : "Похожая формулировка"}
        </Badge>
      </Group>
      <Text size="sm">
        {plural(count, "цитата", "цитаты", "цитат")} · {plural(ids.length, "факт", "факта", "фактов")}.{" "}
        {count > 2 && "Просмотрено " + seen.size + " из " + count + ". Выбирайте записи по номеру."}
      </Text>
      {seen.size < count && (
        <Button
          variant="light"
          size="xs"
          w="fit-content"
          disabled={disabled}
          onClick={() => {
            const next = group.entries.findIndex((_, i) => !seen.has(i));
            if (next >= 0) {
              setRight(next);
              setSeen(new Set([...seen, next]));
              advice.reset();
            }
          }}
        >
          Следующая непросмотренная запись
        </Button>
      )}
      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="sm">
        {showEntry(left, 0)}
        {showEntry(right, 1)}
      </SimpleGrid>
      {model && (needsComparison(group) || revising) && (
        <>
          <Group gap="xs">
            <Button
              variant="light"
              size="xs"
              loading={advice.isPending}
              disabled={disabled}
              onClick={() => advice.mutate()}
            >
              Сравнить с моделью
            </Button>
            <Text c="dimmed" size="xs">
              Две цитаты и соседние фразы. Вызов может быть платным.
            </Text>
          </Group>
          {advice.data?.assessment && (
            <Alert title="Подсказка для сверки">
              {assessment[advice.data.assessment]}
              <Text size="sm" mt="xs">
                1. «{advice.data.first}»
              </Text>
              <Text size="sm">2. «{advice.data.second}»</Text>
            </Alert>
          )}
          {(advice.data?.error || advice.error) && (
            <Alert color="orange">{advice.data?.error || advice.error?.message}</Alert>
          )}
        </>
      )}
      {group.decision && (
        <Text size="sm" fw={600}>
          Сверка · {comparisonLabels[group.decision]} · {group.reviewer} · {formatDateTime(group.reviewed_at)}
        </Text>
      )}
      {!needsComparison(group) && !revising ? (
        <Group><Button variant="default" disabled={disabled} onClick={() => setRevising(true)}>Пересмотреть сверку</Button></Group>
      ) : <>
      <Text size="sm">Решение относится ко всей группе. «Неясно» оставит её в очереди для дальнейшей сверки.</Text>
      <Group gap="xs">
        {(Object.keys(comparisonLabels) as ComparisonDecision[]).map((d) => (
          <Button
            key={d}
            variant="default"
            size="sm"
            disabled={disabled || group.decision === d || (d !== "unresolved" && seen.size < count)}
            onClick={() => save.mutate(d, { onSuccess: () => finish(d) })}
          >
            {comparisonLabels[d]}
          </Button>
        ))}
        {revising && <Button variant="subtle" size="sm" disabled={disabled} onClick={() => setRevising(false)}>Отмена</Button>}
      </Group>
      </>}
      {save.error && (
        <Alert color="red">
          {save.error.message}{" "}
          <Button size="xs" variant="light" onClick={() => refresh()}>
            Обновить
          </Button>
        </Alert>
      )}
    </Stack>
  );
}
