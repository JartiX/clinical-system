import {
  ActionIcon,
  Alert,
  Button,
  Checkbox,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { IconChevronLeft, IconChevronRight, IconSearch, IconZoomIn, IconZoomOut } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { enc, http } from "../../api/client";
import { useDocuments, useMeasurements } from "../../api/queries";
import { nameKey, plural } from "../../lib/format";
import { useFacts, type Overview } from "../facts/facts";
import { url as instrumentsUrl, type Summary } from "../instruments/instruments";
import { Detail, EntryList } from "./Detail";
import { caption, entriesFor, extent, lanes, toDay, toIso, type Range } from "./entries";
import { Tracks } from "./Tracks";
import styles from "./Timeline.module.css";

function PeriodControls({ bounds, range, change }: { bounds: Range; range: Range; change: (range?: Range) => void }) {
  const size = range.end - range.start;
  const full = bounds.end - bounds.start;
  const adjust = (start: number, days: number) => {
    if (days >= full) return change();
    start = Math.max(bounds.start, Math.min(bounds.end - days, Math.round(start)));
    change({ start, end: start + days });
  };
  const zoom = (days: number) => adjust(range.start + (size - days) / 2, days);
  const step = Math.max(1, Math.round(size / 2));
  return (
    <Group gap="xs" align="end">
      <Group gap="xs">
        <DateInput
          label="Начало периода"
          valueFormat="DD.MM.YYYY"
          value={toIso(range.start)}
          w={138}
          minDate={toIso(bounds.start)}
          maxDate={toIso(range.end)}
          onChange={(v) => v && change({ ...range, start: toDay(v) })}
        />
        <DateInput
          label="Конец периода"
          valueFormat="DD.MM.YYYY"
          value={toIso(range.end)}
          w={138}
          minDate={toIso(range.start)}
          maxDate={toIso(bounds.end)}
          onChange={(v) => v && change({ ...range, end: toDay(v) })}
        />
      </Group>
      <Group gap={5}>
        <ActionIcon
          size="lg"
          variant="default"
          aria-label="Раньше"
          disabled={range.start === bounds.start}
          onClick={() => adjust(range.start - step, size)}
        >
          <IconChevronLeft size={17} />
        </ActionIcon>
        <ActionIcon
          size="lg"
          variant="default"
          aria-label="Приблизить"
          disabled={!size}
          onClick={() => zoom(Math.floor(size / 2))}
        >
          <IconZoomIn size={17} />
        </ActionIcon>
        <ActionIcon
          size="lg"
          variant="default"
          aria-label="Отдалить"
          disabled={size === full}
          onClick={() => zoom(size * 2 + 1)}
        >
          <IconZoomOut size={17} />
        </ActionIcon>
        <ActionIcon
          size="lg"
          variant="default"
          aria-label="Позже"
          disabled={range.end === bounds.end}
          onClick={() => adjust(range.start + step, size)}
        >
          <IconChevronRight size={17} />
        </ActionIcon>
        <Button variant="subtle" size="sm" px="xs" disabled={size === full} onClick={() => change()}>
          Весь период
        </Button>
      </Group>
    </Group>
  );
}

export function TimelinePage() {
  const { code = "" } = useParams();
  return <Workspace key={code} code={code} />;
}

function Workspace({ code }: { code: string }) {
  const [params, setParams] = useSearchParams();
  const single = params.get("fact");
  const multiple = params.get("facts") || "";
  const focus = new Set(single ? [single] : multiple.split(",").filter(Boolean));
  const target = single ? "fact=" + single : "facts=" + multiple;
  const [previousTarget, setPreviousTarget] = useState(target);
  const [selection, setSelection] = useState({ ids: single ? [single] : [], group: false });
  const [onlyFocus, setOnlyFocus] = useState(false);
  const [search, setSearch] = useState("");
  const [lane, setLane] = useState<string | null>(null);
  const [period, setPeriod] = useState<Range>();
  const [verified, setVerified] = useState(false);
  if (target !== previousTarget) {
    setPreviousTarget(target);
    setOnlyFocus(false);
    setSelection({ ids: single ? [single] : [], group: false });
  }
  const clearFocus = () => {
    const next = new URLSearchParams(params);
    next.delete("fact");
    next.delete("facts");
    setParams(next, { preventScrollReset: true });
  };
  const { overview } = useFacts(code);
  const documents = useDocuments(code);
  const measurements = useMeasurements(code);
  const scales = useQuery({ queryKey: ["instruments"], queryFn: () => http.get<Summary[]>(instrumentsUrl) });
  const checked = useQuery({
    queryKey: ["patient", code, "facts", "verified"],
    queryFn: () => http.get<Overview>("/api/patients/" + enc(code) + "/facts?verified_only=true"),
    enabled: verified,
    refetchInterval: (query) => (query.state.data?.queued ? 1500 : false),
  });
  const facts = verified ? checked : overview;
  const data = useMemo(
    () =>
      facts.data &&
      documents.data &&
      measurements.data &&
      scales.data &&
      entriesFor(facts.data, documents.data, measurements.data, verified, scales.data),
    [facts.data, documents.data, measurements.data, verified, scales.data],
  );
  const error = facts.error || documents.error || measurements.error || scales.error;
  if (error)
    return (
      <Alert color="red" title="Не удалось загрузить ленту">
        {error.message}
        <Button
          display="block"
          mt="xs"
          onClick={() => {
            void facts.refetch();
            void documents.refetch();
            void measurements.refetch();
            void scales.refetch();
          }}
        >
          Повторить
        </Button>
      </Alert>
    );
  if (!data) return <Loader />;
  const { entries, byId, index } = data;
  const highlighted = entries.filter((e) => focus.has(e.id));
  const bounds = extent(entries);
  const range = period && bounds && period.start >= bounds.start && period.end <= bounds.end ? period : bounds;
  const query = nameKey(search);
  const matching = entries.filter(
    (e) =>
      (!onlyFocus || focus.has(e.id)) &&
      (!lane || e.lane === lane) &&
      (!query || nameKey(caption(e)).includes(query) || e.fact?.sources.some((s) => nameKey(s.quote).includes(query))),
  );
  const undated = matching.filter((e) => !e.range);
  const dated = matching.filter((e) => range && e.range && e.range.start <= range.end && e.range.end >= range.start);
  const selected = selection.ids.flatMap((id) => index.get(id) ?? []);
  if (target === previousTarget && selected.length !== selection.ids.length) {
    setSelection({ ids: selected.map((item) => item.id), group: selection.group });
  }
  const open = (ids: string[]) => setSelection({ ids, group: ids.length > 1 });
  return (
    <Stack gap="sm" miw={0}>
      <Group justify="space-between" gap="xs">
        <Title order={3}>Лента пациента</Title>
        <Checkbox
          label="Только проверенные факты"
          checked={verified}
          onChange={(e) => {
            setVerified(e.currentTarget.checked);
            setPeriod(undefined);
          }}
        />
      </Group>
      {verified && (
        <Text size="sm" c="dimmed">
          Показаны принятые и исправленные факты. Документы остаются на ленте как источники.
        </Text>
      )}
      {facts.data?.queued && (
        <Text size="sm" role="status">
          Извлечение продолжается, лента обновится автоматически.
        </Text>
      )}
      {!!focus.size && (
        <Group gap="sm" className={styles.focusBar}>
          <Text size="sm">
            Выделено {highlighted.length} из {focus.size}
          </Text>
          <Checkbox
            label="Только выделенные"
            checked={onlyFocus}
            onChange={(e) => setOnlyFocus(e.currentTarget.checked)}
          />
          <Button size="xs" variant="subtle" onClick={clearFocus}>
            Снять выделение
          </Button>
          {highlighted.length < focus.size && <Text size="sm">Часть фактов недоступна в этой ленте.</Text>}
        </Group>
      )}
      {!entries.length ? (
        <Text c="dimmed">
          {verified ? "Проверенных данных пока нет." : "На ленте пока нет записей. Загрузите документы или опросники."}
        </Text>
      ) : (
        <>
          <Group gap="xs">
            <TextInput
              placeholder="Поиск по записям и цитатам"
              aria-label="Поиск по записям и цитатам"
              leftSection={<IconSearch size={16} />}
              style={{ flex: "1 1 270px" }}
              miw={0}
              value={search}
              onChange={(e) => setSearch(e.currentTarget.value)}
            />
            <Select
              aria-label="Раздел ленты"
              placeholder="Все разделы"
              clearable
              value={lane}
              onChange={setLane}
              style={{ flex: "1 1 235px" }}
              miw={0}
              data={Object.entries(lanes).map(([value, label]) => ({ value, label }))}
            />
          </Group>
          {range && bounds && bounds.start !== bounds.end && (
            <PeriodControls bounds={bounds} range={range} change={setPeriod} />
          )}
          {range && dated.length ? (
            <Tracks
              range={range}
              entries={dated}
              focus={focus}
              open={(items) => open(items.map((item) => item.id))}
            />
          ) : (
            <Text c="dimmed">
              {matching.length && undated.length === matching.length
                ? "У записей нет даты. Они перечислены ниже."
                : "За выбранный период с такими фильтрами нет записей."}
            </Text>
          )}
          {!!undated.length && (
            <Paper withBorder p="sm">
              <details open={!dated.length || undated.some((e) => focus.has(e.id))} className={styles.undated}>
                <summary>Без даты · {plural(undated.length, "запись", "записи", "записей")}</summary>
                <EntryList items={undated} select={(id) => open([id])} focus={focus} />
              </details>
            </Paper>
          )}
        </>
      )}
      <Detail code={code} byId={byId} items={selected} index={index} group={selection.group} close={() => open([])} />
    </Stack>
  );
}
