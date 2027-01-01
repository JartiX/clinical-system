import {
  Alert,
  Anchor,
  Button,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconBook2, IconBulb, IconPlus, IconSearch } from "@tabler/icons-react";
import { useScopedNotice } from "../../lib/useScopedNotice";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { enc } from "../../api/client";
import { useMeasurements } from "../../api/queries";
import { plural } from "../../lib/format";
import { useFacts } from "../facts/facts";
import {
  type Decision,
  type Hypothesis,
  hasChanges,
  initialDecision,
  statusLabels,
  term,
  useBoard,
  useGuidelines,
  values,
} from "./board";
import { Editor, type Draft } from "./Editor";
import { observations } from "./Evidence";
import { HypothesisRecords } from "./HypothesisRecords";
import { Suggestions } from "./Suggestions";
import { Transfer } from "./Transfer";
import styles from "./Workspace.module.css";

export function HypothesesPage() {
  const { code = "" } = useParams();
  return <Board key={code} code={code} />;
}

function Board({ code }: { code: string }) {
  const notice = useScopedNotice(code);
  const location = useLocation();
  const navigate = useNavigate();
  const handledContext = useRef<string>(undefined);
  const [unavailableContext, setUnavailableContext] = useState(false);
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
  const activeEditor = useRef(editor);
  useLayoutEffect(() => {
    activeEditor.current = editor;
    return () => { activeEditor.current = null; };
  }, [editor]);
  const [suggest, setSuggest] = useState(false);
  const { data: pending } = useQuery<{ suggestions: Decision[] } | null>({
    queryKey: ["suggestions", code], queryFn: skipToken, initialData: null, gcTime: Infinity,
  });
  const key = ["hypothesisDrafts", code];
  const { data: drafts = {} } = useQuery<Record<string, Draft>>({
    queryKey: key,
    queryFn: skipToken,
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
  const open = (record?: Hypothesis, initial?: Decision, excludedContextFacts?: number) => {
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (x) =>
      x.toString(16).padStart(2, "0"),
    ).join("");
    const target = record?.id ?? "draft-" + requestId;
    const draft = drafts[target] ?? {
      base: record,
      requestId,
      value: initial ?? (record ? values(record) : { ...initialDecision(), pro: selectedFact ? [selectedFact.id] : [] }),
      excludedContextFacts,
    };
    if (!drafts[target] && hasChanges(draft.value, draft.base)) update(target, draft);
    edit({ id: target, initial: draft });
  };
  const stale = data.filter((row) => row.needs_review);
  const query = term(search);
  const rows = data.filter(
    (h) =>
      (!filter || (filter === "stale" ? h.needs_review : !h.needs_review && h.status === filter)) &&
      (!query || term([h.title, h.description, h.rationale, h.next_step, h.missing, h.author].join(" ")).includes(query)),
  );
  const current = rows.find((row) => row.id === id) ?? rows[0];
  const draft = editor?.initial;
  const error = board.error || overview.error || library.error || measurements.error;
  const ready = !!(board.data && overview.data && library.data && measurements.data);
  useEffect(() => {
    const incoming: unknown = location.state?.contextFactIds;
    if (!Array.isArray(incoming) || handledContext.current === location.key || !ready || overview.isFetching || overview.isError) return;
    handledContext.current = location.key;
    const pro = incoming.filter((id): id is string => evidence.some(item => item.fact && item.id === id));
    if (pro.length) open(undefined, { ...initialDecision(), pro }, incoming.length - pro.length);
    setUnavailableContext(pro.length === 0);
    void navigate({ pathname: location.pathname, search: location.search, hash: location.hash }, { replace: true });
  }, [evidence, location, navigate, open, overview.isError, overview.isFetching, ready]);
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
  const save = (item: Hypothesis, submitted: Draft) => {
    // После перехода в другую карту не меняем адрес и не стираем более поздние правки.
    const stored = editorId && client.getQueryData<Record<string, Draft>>(key)?.[editorId];
    if (editorId && stored && stored.requestId === submitted.requestId &&
        stored.base?.version === submitted.base?.version && !hasChanges(stored.value, submitted.value)) {
      update(editorId, null);
    }
    if (!editor || activeEditor.current !== editor) return;
    client.setQueryData<Hypothesis[]>(["patient", code, "hypotheses"], (prev) => [
      item,
      ...(prev ?? []).filter((x) => x.id !== item.id),
    ]);
    edit(null);
    setFilter(null);
    setSearch("");
    setParams({ id: item.id }, { replace: true });
    notice.notify({ color: "teal", message: "Гипотеза сохранена · версия " + item.version });
  };
  return (
    <Stack gap="md" className={styles.page} onClickCapture={notice.dismiss} onChangeCapture={notice.dismiss}>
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
      {unavailableContext &&
        <Alert color="orange" withCloseButton onClose={() => setUnavailableContext(false)}>
          Связанные факты больше недоступны для гипотезы. Проверьте их актуальные версии.
        </Alert>}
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
            <HypothesisRecords code={code} rows={rows} current={current} evidence={evidence} items={items}
              hasDraft={!!drafts[current.id]} open={open}
              select={id => setParams({ id }, { replace: true })} />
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
