import {
  Alert,
  Anchor,
  Badge,
  Button,
  Divider,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconBook2, IconBulb, IconPlus, IconSearch, IconTimeline } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { enc } from "../../api/client";
import { useMeasurements } from "../../api/queries";
import { formatDateTime, plural } from "../../lib/format";
import { useFacts } from "../facts/facts";
import {
  type Decision,
  type Hypothesis,
  type Revision,
  type Guideline,
  hasChanges,
  initialDecision,
  statusLabels,
  term,
  useBoard,
  useGuidelines,
  values,
} from "./board";
import { Editor, type Draft } from "./Editor";
import { Arguments, observations, type Observation } from "./Evidence";
import { Attached } from "./Guidelines";
import { Suggestions } from "./Suggestions";
import { Transfer } from "./Transfer";
import styles from "./Workspace.module.css";

const statusColors = { proposed: "blue", accepted: "teal", rejected: "gray", needs_data: "yellow" };

function State({ record }: { record: Hypothesis | Revision }) {
  if ("needs_review" in record && record.needs_review)
    return (
      <Badge variant="light" color="orange" tt="none">
        Пересмотреть
      </Badge>
    );
  return (
    <Badge variant="light" color={statusColors[record.status]} tt="none">
      {statusLabels[record.status]}
    </Badge>
  );
}

function Details({
  code,
  record,
  evidence,
  items,
  current,
}: {
  code: string;
  record: Revision;
  evidence: Observation[];
  items: Guideline[];
  current?: Hypothesis;
}) {
  const links = [...record.pro, ...record.contra].filter(
    (id) => evidence.some((e) => e.id === id) && !current?.stale_fact_ids.includes(id),
  );
  return (
    <Stack gap="sm" className={styles.page}>
      <Group gap="xs">
        <State record={record} />
        <Text size="xs" c="dimmed">
          Версия {record.version} · {record.author} · {formatDateTime(record.updated_at)}
        </Text>
      </Group>
      <Title order={4}>{record.title}</Title>
      {current?.needs_review && (
        <Alert color="orange" title="Изменились основания">
          Предыдущее решение «{statusLabels[current.status]}». Проверьте устаревшие факты и редакции рекомендаций до
          повторного решения.
        </Alert>
      )}
      {record.description && (
        <Text className={styles.body} size="sm">
          {record.description}
        </Text>
      )}
      <Divider />
      <Arguments code={code} record={record} evidence={evidence} current={current} />
      {!!links.length && (
        <Anchor component={Link} size="sm" to={"/patients/" + enc(code) + "/timeline?facts=" + links.join(",")}>
          <Group gap={6} component="span">
            <IconTimeline size={17} />
            Показать основания на ленте
          </Group>
        </Anchor>
      )}
      <Divider />
      <Text size="sm" fw={600}>
        Клинические рекомендации · {record.guideline_ids.length}
      </Text>
      {record.guideline_ids.length ? (
        <Attached items={items} ids={record.guideline_ids} />
      ) : (
        <Text size="sm" c="dimmed">
          Пункты ещё не выбраны
        </Text>
      )}
      {(record.missing || record.next_step) && (
        <div className={styles.columns}>
          {record.missing && (
            <div>
              <Text size="sm" fw={600}>
                Чего не хватает
              </Text>
              <Text size="sm" className={styles.body}>
                {record.missing}
              </Text>
            </div>
          )}
          {record.next_step && (
            <div>
              <Text size="sm" fw={600}>
                Следующий шаг
              </Text>
              <Text size="sm" className={styles.body}>
                {record.next_step}
              </Text>
            </div>
          )}
        </div>
      )}
      {record.rationale && (
        <div>
          <Text size="sm" fw={600}>
            Обоснование решения
          </Text>
          <Text className={styles.body} size="sm">
            {record.rationale}
          </Text>
        </div>
      )}
      {record.origin === "model" && (
        <Text size="xs" c="dimmed">
          Исходное предложение модели · решение сохраняет врач
        </Text>
      )}
    </Stack>
  );
}

export function HypothesesPage() {
  const { code = "" } = useParams();
  return <Board key={code} code={code} />;
}

function Board({ code }: { code: string }) {
  const [params, setParams] = useSearchParams();
  const client = useQueryClient();
  const board = useBoard(code);
  const library = useGuidelines();
  const { overview } = useFacts(code);
  const measurements = useMeasurements(code);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<string | null>(null);
  const [editor, edit] = useState<{ id: string; initial: Draft } | null>(null);
  const editorId = editor?.id;
  const [suggest, setSuggest] = useState(false);
  const { data: pending } = useQuery<{ suggestions: Decision[] } | null>({
    queryKey: ["suggestions", code], enabled: false, initialData: null, gcTime: Infinity,
  });
  const key = ["hypothesisDrafts", code];
  const { data: drafts } = useQuery<Record<string, Draft>>({
    queryKey: key,
    enabled: false,
    initialData: {},
    gcTime: Infinity,
  });
  const update = (id: string, draft: Draft | null) => {
    client.setQueryData<Record<string, Draft>>(key, (prev) => {
      const next = { ...prev };
      if (draft && hasChanges(draft.value, draft.base)) next[id] = draft;
      else delete next[id];
      return next;
    });
  };
  const id = params.get("id");
  const focus = params.get("fact");
  const data = board.data ?? [];
  const evidence = observations(overview.data?.facts ?? [], measurements.data ?? []);
  const selectedFact = evidence.find((i) => i.id === focus);
  const open = (record?: Hypothesis, initial?: Decision) => {
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (x) =>
      x.toString(16).padStart(2, "0"),
    ).join("");
    const target = record?.id ?? "draft-" + requestId;
    const draft = drafts[target] ?? {
      base: record,
      requestId,
      value: initial ?? (record ? values(record) : { ...initialDecision(), pro: selectedFact ? [selectedFact.id] : [] }),
    };
    if (!drafts[target] && hasChanges(draft.value, draft.base)) update(target, draft);
    edit({ id: target, initial: draft });
  };
  const stale = data.filter((row) => row.needs_review);
  const rows = data.filter(
    (h) =>
      (!filter || (filter === "stale" ? h.needs_review : !h.needs_review && h.status === filter)) &&
      term([h.title, h.description, h.rationale, h.next_step, h.missing, h.author].join(" ")).includes(term(search)),
  );
  const current = rows.find((row) => row.id === id) ?? rows[0];
  const draft = editor?.initial;
  const error = board.error || overview.error || library.error || measurements.error;
  const reload = () => {
    void board.refetch();
    void overview.refetch();
    void library.refetch();
    void measurements.refetch();
  };
  if (error && (!board.data || !overview.data || !library.data || !measurements.data))
    return (
      <Alert color="red">
        {error.message}{" "}
        <Button size="xs" onClick={reload}>
          Повторить
        </Button>
      </Alert>
    );
  if (!board.data || !overview.data || !library.data || !measurements.data) return <Loader />;
  const items = library.data;
  const save = (item: Hypothesis) => {
    client.setQueryData<Hypothesis[]>(["patient", code, "hypotheses"], (prev) => [
      item,
      ...(prev ?? []).filter((x) => x.id !== item.id),
    ]);
    if (editorId) update(editorId, null);
    edit(null);
    setFilter(null);
    setSearch("");
    setParams({ id: item.id }, { replace: true });
    notifications.show({ color: "teal", message: "Гипотеза сохранена · версия " + item.version });
  };
  return (
    <Stack gap="md" className={styles.page}>
      <Group justify="space-between" gap="sm">
        <div>
          <Title order={3}>Гипотезы</Title>
          <Text size="sm" c="dimmed">
            {plural(evidence.length, "проверенное основание", "проверенных основания", "проверенных оснований")} ·{" "}
            {plural(items.filter((g) => g.is_current).length, "пункт КР", "пункта КР", "пунктов КР")}
          </Text>
        </div>
        <Group gap="xs">
          {!!data.length && <Transfer code={code} board={data} drafts={drafts} update={update} reload={reload} />}
          <Button size="sm" variant="default" component={Link} to="/guidelines" leftSection={<IconBook2 size={16} />}>
            Рекомендации
          </Button>
          {(overview.data.model_available || pending) && (
            <Button
              variant="light"
              onClick={() => setSuggest(true)}
              disabled={!pending && (!evidence.length || !items.some((g) => g.is_current))}
            >
              Предложения модели{pending && " · " + pending.suggestions.length}
            </Button>
          )}
          <Button leftSection={<IconPlus size={16} />} onClick={() => open()}>
            Новая гипотеза
          </Button>
        </Group>
      </Group>
      {error && (
        <Alert color="orange">
          Не удалось обновить карту.{" "}
          <Button variant="subtle" size="xs" onClick={reload}>
            Повторить
          </Button>
        </Alert>
      )}
      {focus && (
        <Alert color={selectedFact ? "blue" : "orange"} withCloseButton onClose={() => setParams({})}>
          {selectedFact
            ? "К новой гипотезе будет добавлен довод за · " + selectedFact.label + " · " + selectedFact.detail
            : "Основание недоступно. Проверьте текущую версию факта."}
        </Alert>
      )}
      {!!Object.keys(drafts).length && !draft && (
        <Paper withBorder p="sm">
          <Text size="sm" fw={600}>
            Черновики в этой вкладке
          </Text>
          {Object.entries(drafts).map(([k, d]) => (
            <Group key={k} mt="xs" gap="xs">
              <Anchor size="sm" component="button" ta="left" onClick={() => edit({ id: k, initial: d })}>
                {d.value.title || "Без названия"}
              </Anchor>
              <Text size="xs" c="dimmed">
                {d.base ? "Правка версии " + d.base.version : "Новая гипотеза"}
              </Text>
            </Group>
          ))}
          <Text c="dimmed" size="xs" mt={4}>
            После перезагрузки или выхода черновики удалятся.
          </Text>
        </Paper>
      )}
      {!!stale.length && (
        <Alert color="orange">
          <Group justify="space-between">
            <Text size="sm">Изменились основания у гипотез · {stale.length}</Text>
            <Button
              size="xs"
              variant="default"
              onClick={() => {
                setSearch("");
                setFilter("stale");
                setParams({});
              }}
            >
              Показать для пересмотра
            </Button>
          </Group>
        </Alert>
      )}
      {id && !data.some((h) => h.id === id) && (
        <Alert color="orange">Ссылка на гипотезу недоступна в этой карте.</Alert>
      )}
      {!data.length ? (
        <Paper withBorder p="xl">
          <Stack align="center" gap="sm" ta="center" py="lg">
            <IconBulb size={32} color="var(--mantine-primary-color-filled)" />
            <Title order={4}>Гипотез пока нет</Title>
            <Text size="sm" c="dimmed" maw={470}>
              Сформулируйте вопрос, отметьте доводы за и против, затем сверьте их с текстом рекомендаций.
            </Text>
            {!evidence.length && (
              <Anchor component={Link} size="sm" to={"/patients/" + enc(code) + "/facts"}>
                Перейти к проверке фактов
              </Anchor>
            )}
          </Stack>
        </Paper>
      ) : (
        <>
          <Group gap="xs">
            <TextInput
              style={{ flex: "2 1 235px" }}
              placeholder="Поиск по гипотезам"
              aria-label="Поиск по гипотезам"
              leftSection={<IconSearch size={16} />}
              value={search}
              onChange={(e) => {
                setSearch(e.currentTarget.value);
                setParams({}, { replace: true });
              }}
            />
            <Select
              style={{ flex: "1 1 205px" }}
              aria-label="Статус гипотезы"
              clearable
              placeholder="Все статусы"
              data={Object.entries({ ...statusLabels, stale: "Пересмотреть" }).map(([value, label]) => ({
                value,
                label,
              }))}
              value={filter}
              onChange={(v) => {
                setFilter(v);
                setParams({}, { replace: true });
              }}
            />
            <Button size="sm" variant="subtle" onClick={reload}>
              Обновить
            </Button>
          </Group>
          {current ? (
            <div className={styles.split}>
              <div className={styles.panel}>
                {rows.map((h) => (
                  <UnstyledButton
                    key={h.id}
                    className={styles.item}
                    data-active={current.id === h.id}
                    onClick={() => setParams({ id: h.id }, { replace: true })}
                  >
                    <Stack gap={6}>
                      <State record={h} />
                      <Text size="sm" fw={600}>
                        {h.title}
                      </Text>
                      <Text c="dimmed" size="xs">
                        За {h.pro.length} · Против {h.contra.length} · Пунктов КР {h.guideline_ids.length}
                      </Text>
                    </Stack>
                  </UnstyledButton>
                ))}
              </div>
              <Paper withBorder p="md" key={current.id + "-" + current.version} className={styles.page}>
                <Details record={current} current={current} code={code} evidence={evidence} items={items} />
                <Group mt="md" gap="xs">
                  <Button onClick={() => open(current)}>
                    {drafts[current.id] ? "Продолжить правку" : "Пересмотреть решение"}
                  </Button>
                </Group>
                {current.history.length > 1 && (
                  <details className={styles.detail}>
                    <summary>Прежние версии · {current.history.length - 1}</summary>
                    {current.history
                      .slice(0, -1)
                      .reverse()
                      .map((v) => (
                        <details key={v.version} className={styles.detail}>
                          <summary>
                            Версия {v.version} · {formatDateTime(v.updated_at)} · {v.author}
                          </summary>
                          <Details record={v} code={code} items={items} evidence={evidence} />
                          <Button
                            variant="light"
                            size="xs"
                            mt="sm"
                            disabled={!!drafts[current.id]}
                            onClick={() => open(current, { ...values(v), status: "proposed", rationale: "" })}
                          >
                            Взять за основу новой версии
                          </Button>
                        </details>
                      ))}
                  </details>
                )}
              </Paper>
            </div>
          ) : (
            <Text c="dimmed">По этим условиям гипотез нет.</Text>
          )}
        </>
      )}
      {draft && editorId && (
        <Editor
          key={editorId}
          draft={draft}
          code={code}
          evidence={evidence}
          items={items}
          update={(d) => update(editorId, d)}
          current={data.find((row) => row.id === editorId)}
          close={() => edit(null)}
          saved={save}
        />
      )}
      {suggest && (
        <Suggestions
          code={code}
          evidence={evidence}
          items={items}
          close={() => setSuggest(false)}
          choose={(d) => {
            setSuggest(false);
            open(undefined, d);
          }}
        />
      )}
    </Stack>
  );
}
