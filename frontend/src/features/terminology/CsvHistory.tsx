import {
  Alert, Badge, Button, Checkbox, Group, Loader, Paper, Select, Stack, Text, TextInput, Title,
} from "@mantine/core";
import { IconArrowLeft, IconSearch } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { http } from "../../api/client";
import { formatDateTime, nameKey, plural } from "../../lib/format";
import { BatchDecisionDialog, RollbackDialog } from "./CsvModeration";
import { CsvTerm } from "./CsvTerm";
import { EditTerm } from "./EditTerm";
import {
  batchKey, batchUrl, csvRowsPerPage, importsKey, importsUrl, type Batch, type BatchDetail,
} from "./csv";
import { statuses } from "./terminology";
import styles from "./Terminology.module.css";

type Choice = "approved" | "rejected";
const historyStatuses = [
  { value: "pending", label: "Есть строки на проверке" },
  { value: "reviewed", label: "Проверка завершена" },
  { value: "rolled_back", label: "Откат выполнен" },
];
const rowStatuses = {
  ...statuses,
  duplicate: { label: "Дубль", color: "gray" },
  excluded: { label: "Исключено", color: "gray" },
};

export function CsvHistory({ batchId, expert, select }: {
  batchId: string | null;
  expert: boolean;
  select: (id: string | null) => void;
}) {
  return batchId
    ? <BatchView key={batchId} id={batchId} expert={expert} back={() => select(null)} />
    : <BatchList select={select} />;
}

function BatchList({ select }: { select: (id: string) => void }) {
  const history = useQuery({ queryKey: importsKey, queryFn: () => http.get<Batch[]>(importsUrl) });
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const batches = (history.data ?? []).filter(batch => {
    const state = batch.rolled_back_at ? "rolled_back" : batch.counts.pending ? "pending" : "reviewed";
    return (!status || state === status) &&
      nameKey([batch.id, batch.created_by, formatDateTime(batch.created_at)].join(" ")).includes(nameKey(query));
  });
  const total = Math.ceil(batches.length / csvRowsPerPage);
  const currentPage = Math.min(page, Math.max(1, total));

  return (
    <Stack gap="sm">
      <Title order={3} size="h4">История импорта</Title>
      {history.isError ? <HistoryError message={history.error.message} retry={() => void history.refetch()} />
        : !history.data ? <Loader size="sm" aria-label="Загружаем партии" />
          : history.data.length === 0 ? <Text size="sm" c="dimmed">Партии CSV пока не загружали.</Text>
            : <>
              <div className={styles.filters}>
                <TextInput label="Найти партию" placeholder="Номер, автор или дата" value={query}
                  leftSection={<IconSearch size={16} />}
                  onChange={event => { setQuery(event.currentTarget.value); setPage(1); }} />
                <Select label="Состояние партии" placeholder="Все партии" value={status} clearable data={historyStatuses}
                  onChange={value => { setStatus(value); setPage(1); }} />
              </div>
              <Text c="dimmed" size="sm" role="status">{plural(batches.length, "партия", "партии", "партий")}</Text>
              {batches.length > 0 && <Paper ref={listTop} tabIndex={-1} withBorder className={styles.list}>
                {batches.slice((currentPage - 1) * csvRowsPerPage, currentPage * csvRowsPerPage).map(batch => (
                  <div key={batch.id} className={styles.row}>
                    <Stack gap={6}>
                      <Group gap="xs">
                        <Text fw={600}>{formatDateTime(batch.created_at)}</Text>
                        <Text size="xs" c="dimmed">№ {batch.id.slice(0, 8)}</Text>
                        <Text size="sm" c="dimmed">{batch.created_by}</Text>
                        {batch.rolled_back_at && <Badge color="gray" variant="light">Откат выполнен</Badge>}
                      </Group>
                      <BatchCounts batch={batch} />
                    </Stack>
                    <Button size="xs" variant="light" onClick={() => select(batch.id)}>Открыть партию</Button>
                  </div>
                ))}
              </Paper>}
              {total > 1 && <PageNavigation returnTo={listTop} total={total} value={currentPage} onChange={setPage} />}
            </>}
    </Stack>
  );
}

function BatchView({ id, expert, back }: { id: string; expert: boolean; back: () => void }) {
  const batch = useQuery({ queryKey: batchKey(id), queryFn: () => http.get<BatchDetail>(batchUrl(id)) });
  return (
    <Stack gap="sm">
      <Group>
        <Button size="sm" variant="subtle" leftSection={<IconArrowLeft size={16} />} onClick={back}>К списку партий</Button>
      </Group>
      {batch.isError ? <HistoryError message={batch.error.message} retry={() => void batch.refetch()} />
        : !batch.data ? <Loader size="sm" aria-label="Загружаем партию" />
          : <BatchContent batch={batch.data} expert={expert} />}
    </Stack>
  );
}

function BatchContent({ batch, expert }: { batch: BatchDetail; expert: boolean }) {
  const client = useQueryClient();
  const [status, setStatus] = useState<string | null>(expert && batch.counts.pending ? "pending" : null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const [selection, setSelection] = useState({ revision: batch.revision, ids: [] as string[] });
  const selectedIds = selection.revision === batch.revision ? selection.ids : [];
  const setSelectedIds = (ids: string[]) => setSelection({ revision: batch.revision, ids });
  const [decision, setDecision] = useState<Choice | null>(null);
  const [rollback, setRollback] = useState(false);
  const pending = batch.rows.filter(row => row.status === "pending");
  const ids = new Set(selectedIds);
  const selected = pending.filter(row => ids.has(row.id));
  const selectedSet = new Set(selected.map(row => row.id));
  const rowById = new Map(batch.rows.map(row => [row.id, row]));
  const targets = new Set(selected.map(row => row.target_id));
  const missingConcepts = pending.filter(row => !selectedSet.has(row.id) && targets.has(row.id));
  const unavailableConcepts = selected.filter(row => {
    const target = row.target_id && rowById.get(row.target_id);
    return target && (target.status === "rejected" || target.status === "revoked");
  });
  const missingAliases = pending.filter(row => !selectedSet.has(row.id) &&
    row.target_id && selectedSet.has(row.target_id));
  const [showAllDependencies, setShowAllDependencies] = useState(false);
  const canModerate = expert && !batch.rolled_back_at;
  const canRollback = canModerate && !!(batch.counts.approved || batch.counts.pending);
  const items = [
    ...batch.rows.map(row => ({ line: row.line, stage: row.status, row })),
    ...batch.duplicates.map(line => ({ line, stage: "duplicate" as const, row: null })),
    ...(batch.excluded ?? []).map(line => ({ line, stage: "excluded" as const, row: null })),
  ].sort((a, b) => a.line - b.line).filter(({ line, stage, row }) =>
    (!status || stage === status) &&
    nameKey([line, row?.label, row?.alias, row?.code, row?.reviewed_by].join(" ")).includes(nameKey(query)));
  const total = Math.ceil(items.length / csvRowsPerPage);
  const currentPage = Math.min(page, Math.max(1, total));
  const visible = items.slice((currentPage - 1) * csvRowsPerPage, currentPage * csvRowsPerPage);
  const visiblePending = visible.flatMap(item => item.row?.status === "pending" ? [item.row.id] : []);
  const allVisibleChecked = visiblePending.length > 0 && visiblePending.every(id => selectedSet.has(id));
  const hiddenCount = selected.filter(row => !visiblePending.includes(row.id)).length;
  const selectRows = (ids: string[]) => setSelectedIds([...new Set([...selectedIds, ...ids])]);
  const clearRows = (ids: string[]) => setSelectedIds(selectedIds.filter(id => !ids.includes(id)));

  return (
    <Stack gap="md">
      <Paper withBorder p="md">
        <Stack gap="xs">
          <Group justify="space-between" align="flex-start">
            <Stack gap={3}>
              <Title order={3} size="h4">Партия № {batch.id.slice(0, 8)} от {formatDateTime(batch.created_at)}</Title>
              <Text size="sm" c="dimmed">Автор загрузки — {batch.created_by}</Text>
            </Stack>
            {canRollback && <Button color="red" size="sm" variant="light" disabled={batch.blockers > 0}
              onClick={() => setRollback(true)}>Откатить партию</Button>}
          </Group>
          <BatchCounts batch={batch} />
          {batch.rolled_back_at && <Text size="sm" c="dimmed">
            Откат — {batch.rolled_back_by} · {formatDateTime(batch.rolled_back_at)}
          </Text>}
          {canRollback && batch.blockers > 0 && <Alert color="orange" title="Откат заблокирован">
            Действующие или ожидающие проверки синонимы вне этой партии ссылаются на её понятия.
            Таких синонимов: {batch.blockers}.
            {batch.dependencies?.slice(0, showAllDependencies ? undefined : 5).map((dependency, index) => (
              <Text size="sm" mt={4} key={index}>
                «{dependency.alias}» → «{dependency.label}» · {statuses[dependency.status].label}
              </Text>
            ))}
            {batch.blockers > 5 && <Button variant="subtle" size="xs"
              onClick={() => setShowAllDependencies(!showAllDependencies)}>
              {showAllDependencies ? "Свернуть" : "Показать все зависимости"}
            </Button>}
            <Text size="sm" mt="xs">В «Предложениях» найдите синоним по названию. Для ожидающего синонима
              из CSV откройте его партию. Утверждённый синоним можно отозвать в карточке понятия.</Text>
          </Alert>}
        </Stack>
      </Paper>
      <div className={styles.filters}>
        <TextInput value={query} label="Поиск по строкам" placeholder="Номер, название или код"
          leftSection={<IconSearch size={16} />} onChange={event => { setQuery(event.currentTarget.value); setPage(1); }} />
        <Select label="Статус строки" placeholder="Все строки" value={status} clearable
          data={Object.entries(rowStatuses).map(([value, { label }]) => ({ value, label }))}
          onChange={value => { setStatus(value); setPage(1); }} />
      </div>
      {canModerate && pending.length > 0 && <Paper withBorder p="sm" className={styles.csvSelection}>
        <Stack gap="xs">
          {selection.revision !== batch.revision && selection.ids.length > 0 &&
            <Alert color="orange">Строки партии изменились. Проверьте их и выберите заново.</Alert>}
          <Group gap="xs" justify="space-between">
            <Text size="sm" fw={600} role="status">
              Выбрано {selected.length} из {pending.length}{hiddenCount > 0 && ` · вне страницы: ${hiddenCount}`}
            </Text>
            <Group gap={4}>
              <Button size="xs" variant="subtle" disabled={selected.length === pending.length}
                onClick={() => setSelectedIds(pending.map(row => row.id))}>Выбрать все ожидающие</Button>
              {selected.length > 0 && <Button size="xs" variant="subtle" color="gray"
                onClick={() => setSelectedIds([])}>Снять выбор</Button>}
            </Group>
          </Group>
          {visiblePending.length > 0 && <Checkbox label="Выбрать ожидающие строки на странице"
            checked={allVisibleChecked} indeterminate={!allVisibleChecked && visiblePending.some(id => selectedSet.has(id))}
            onChange={event => event.currentTarget.checked ? selectRows(visiblePending) : clearRows(visiblePending)} />}
          {selected.length > 0 && <>
            {missingConcepts.length > 0 && <Group gap={4}>
              <Text size="sm">Для утверждения синонимов выберите их ожидающие понятия.</Text>
              <Button size="xs" variant="subtle"
                onClick={() => selectRows(missingConcepts.map(row => row.id))}>Добавить понятия · {missingConcepts.length}</Button>
            </Group>}
            {unavailableConcepts.length > 0 &&
              <Text size="sm" c="red">В выбранных строках есть синонимы с отклонёнными или отозванными понятиями.</Text>}
            {missingAliases.length > 0 && <Group gap={4}>
              <Text size="sm">Для отклонения понятий выберите их ожидающие синонимы.</Text>
              <Button size="xs" variant="subtle"
                onClick={() => selectRows(missingAliases.map(row => row.id))}>Добавить синонимы · {missingAliases.length}</Button>
            </Group>}
            <Group gap="xs">
              <Button size="sm" color="teal" disabled={missingConcepts.length > 0 || unavailableConcepts.length > 0}
                onClick={() => setDecision("approved")}>Утвердить выбранные</Button>
              <Button size="sm" variant="light" color="red" disabled={missingAliases.length > 0}
                onClick={() => setDecision("rejected")}>Отклонить выбранные</Button>
            </Group>
          </>}
        </Stack>
      </Paper>}
      <Text size="sm" c="dimmed" role="status">{plural(items.length, "строка", "строки", "строк")}</Text>
      {items.length > 0 && <Paper ref={listTop} tabIndex={-1} withBorder className={styles.csvList}>
        {visible.map(({ line, stage, row }) => {
          const target = row?.target_id ? rowById.get(row.target_id) : undefined;
          return (
            <div className={styles.csvLine} key={line}>
              <Group gap="xs" justify="space-between">
                <Group gap="xs">
                  {canModerate && row?.status === "pending" && <Checkbox aria-label={`Выбрать строку ${line}`}
                    checked={selectedSet.has(row.id)}
                    onChange={event => event.currentTarget.checked ? selectRows([row.id]) : clearRows([row.id])} />}
                  <Text size="xs" c="dimmed">Строка {line}</Text>
                  <Badge color={rowStatuses[stage].color} variant="light">{rowStatuses[stage].label}</Badge>
                </Group>
                {row && <EditTerm entry={row} onSaved={() => {
                  void client.invalidateQueries({ queryKey: importsKey });
                }} />}
              </Group>
              {row ? <CsvTerm row={row} /> : <Text size="sm" c="dimmed">
                {stage === "duplicate" ? "Совпадение пропущено при импорте." : "Строку исключили перед импортом."}
              </Text>}
              {target && <Text size="sm" c="dimmed">Понятие из строки {target.line} · {statuses[target.status].label}</Text>}
              {row?.reviewed_by && <Text size="xs" c="dimmed">
                Решение: {row.reviewed_by} · {formatDateTime(row.reviewed_at)}
              </Text>}
            </div>
          );
        })}
      </Paper>}
      {total > 1 && <PageNavigation returnTo={listTop} total={total} value={currentPage} onChange={setPage} />}
      {decision && <BatchDecisionDialog batch={batch} rows={selected} status={decision} hiddenCount={hiddenCount}
        close={() => setDecision(null)} onSaved={result => {
          setSelectedIds([]);
          if (status === "pending" && !result.counts.pending) {
            setStatus(null);
            setPage(1);
          }
          setDecision(null);
        }} />}
      {rollback && <RollbackDialog batch={batch} close={() => setRollback(false)} onSaved={() => {
        setSelectedIds([]);
        setStatus(null);
        setRollback(false);
      }} />}
    </Stack>
  );
}

function BatchCounts({ batch }: { batch: Batch }) {
  return (
    <Group gap={6}>
      <Text size="sm" c="dimmed">{plural(batch.total, "строка", "строки", "строк")}</Text>
      {Object.entries(rowStatuses).map(([key, { label, color }]) => {
        const count = batch.counts[key as keyof Batch["counts"]];
        return count > 0 ? <Badge key={key} variant="light" color={color}>{label} · {count}</Badge> : null;
      })}
    </Group>
  );
}

function HistoryError({ message, retry }: { message: string; retry: () => void }) {
  return <Alert color="red" title="Не удалось загрузить историю">
    {message}
    <Button size="xs" mt="xs" display="block" onClick={retry}>Повторить</Button>
  </Alert>;
}
