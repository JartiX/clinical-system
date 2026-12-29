import {
  Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper, Select, SimpleGrid, Stack, Text, TextInput, Title,
} from "@mantine/core";
import { IconDownload, IconRefresh, IconSearch } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { http } from "../../api/client";
import { formatDateTime, nameKey, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { csvRowsPerPage, downloadFile, type CsvValues } from "./csv";
import { CsvTerm } from "./CsvTerm";
import { factTypeLabel, terminologyUrl } from "./terminology";
import styles from "./Terminology.module.css";

const actions = {
  baseline: "Исходная версия",
  edit: "Исправление записи",
  approve: "Утверждение предложений",
  revoke: "Отзыв записей",
  rollback: "Откат партии",
  base_edit: "Переименование базового понятия",
};
type Snapshot = {
  number: number;
  created_at: string;
  actor: string | null;
  action: keyof typeof actions;
  terms: number;
  aliases: number;
};
type Difference = { before: CsvValues | null; after: CsvValues | null };

export function DictionaryVersions({ admin = false }: { admin?: boolean }) {
  const url = (admin ? "/api/admin/terminology" : terminologyUrl) + "/snapshots";
  const versions = useQuery({
    queryKey: ["terminology", "snapshots", url],
    queryFn: () => http.get<Snapshot[]>(url),
  });
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState<Snapshot | null>(null);
  const rows = versions.data ?? [];
  const total = Math.ceil(rows.length / csvRowsPerPage);
  const current = Math.min(page, Math.max(total, 1));
  return (
    <Stack gap="sm">
      <Group justify="space-between" gap="xs">
        <Title order={2} size="h4">История публикаций</Title>
        <Button size="xs" variant="default" leftSection={<IconRefresh size={15} />} loading={versions.isFetching}
          onClick={() => void versions.refetch()}>Обновить</Button>
      </Group>
      {versions.error && <Alert color="red" title="Не удалось загрузить версии">{versions.error.message}</Alert>}
      {versions.isLoading && <Loader size="sm" aria-label="Загружаем версии словаря" />}
      {versions.data && !rows.length && <Paper p="md" withBorder>
        <Text fw={600}>История пока пуста</Text>
        <Text size="sm" c="dimmed">
          При первой публикации система сохранит словарь до и после изменения. {admin ? "Текущий словарь можно скачать выше." : "Текущий словарь можно скачать на вкладке CSV."}
        </Text>
      </Paper>}
      {rows.length > 0 && <>
        <Text size="sm" c="dimmed">
          В каждом CSV — весь словарь на момент публикации.
          {!admin && " Чтобы вернуть название, откройте версии в карточке понятия. Изменения из CSV проходят проверку эксперта."}
        </Text>
        <Paper ref={listTop} tabIndex={-1} withBorder className={styles.list}>
          {rows.slice((current - 1) * csvRowsPerPage, current * csvRowsPerPage).map(item =>
            <SnapshotRow url={url} key={item.number} item={item} latest={item === rows[0]}
              compare={item !== rows[rows.length - 1] ? () => setSelected(item) : undefined} />)}
        </Paper>
        {total > 1 && <PageNavigation returnTo={listTop} total={total} value={current} onChange={setPage} />}
      </>}
      {selected && <Comparison url={url} target={selected} previous={rows.filter(item => item.number < selected.number)}
        close={() => setSelected(null)} />}
    </Stack>
  );
}

function SnapshotRow({ url, item, latest, compare }: { url: string; item: Snapshot; latest: boolean; compare?: () => void }) {
  const download = useMutation({
    mutationFn: () => downloadFile(url + "/" + item.number + "/export.csv", "terminology-v" + item.number + ".csv"),
  });
  return (
    <div className={styles.row}>
      <Stack gap={4} className={styles.csvFile}>
        <Group gap="xs">
          <Text size="sm" fw={600}>Версия {item.number} · {actions[item.action]}</Text>
          {latest && <Badge variant="light" color="teal">Последняя</Badge>}
        </Group>
        <Text size="sm">{formatDateTime(item.created_at)}{item.actor && " · " + item.actor}</Text>
        <Text size="xs" c="dimmed">
          {plural(item.terms, "понятие", "понятия", "понятий")} · {plural(item.aliases, "синоним", "синонима", "синонимов")}
        </Text>
        {download.error && <Alert color="red" title="Не удалось скачать CSV">{download.error.message}</Alert>}
      </Stack>
      <Group gap="xs">
        {compare && <Button size="xs" variant="light" onClick={compare}>Сравнить</Button>}
        <Button size="xs" variant="default" loading={download.isPending} onClick={() => download.mutate()}
          leftSection={<IconDownload size={15} />}>Скачать CSV</Button>
      </Group>
    </div>
  );
}

function Comparison({ url, target, previous, close }: { url: string; target: Snapshot; previous: Snapshot[]; close: () => void }) {
  const mobile = useIsMobile();
  const [from, setFrom] = useState(previous[0].number);
  const diff = useQuery({
    queryKey: ["terminology", "compare", url, target.number, from],
    queryFn: () => http.get<Difference[]>(url + "/" + target.number + "/compare?previous=" + from),
  });
  return (
    <Modal opened size="xl" fullScreen={mobile} title={"Сравнение версий словаря · № " + from + " → № " + target.number}
      onClose={close} closeButtonProps={{ "aria-label": "Закрыть" }}>
      <Stack gap="sm">
        <Select label={"С какой версией сравнить № " + target.number + " от " + formatDateTime(target.created_at)}
          allowDeselect={false} value={String(from)} onChange={value => value && setFrom(Number(value))}
          data={previous.map(item => ({ value: String(item.number), label: "№ " + item.number + " · " + formatDateTime(item.created_at) }))} />
        {diff.isLoading && <Loader aria-label="Сравниваем версии" size="sm" />}
        {diff.error && <Alert color="red" title="Не удалось сравнить версии">
          {diff.error.message}
          <Button size="xs" display="block" mt="xs" loading={diff.isFetching} onClick={() => void diff.refetch()}>Повторить</Button>
        </Alert>}
        {diff.data && (diff.data.length
          ? <Differences key={from} rows={diff.data} />
          : <Text size="sm" role="status">Состав словаря совпадает.</Text>)}
      </Stack>
    </Modal>
  );
}

const changes = {
  added: { label: "Добавлено", color: "teal" },
  removed: { label: "Удалено", color: "red" },
  edited: { label: "Изменено", color: "blue" },
};
const changeKind = (item: Difference) => !item.before ? "added" : !item.after ? "removed" : "edited";

function Differences({ rows }: { rows: Difference[] }) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<string | null>(null);
  const [aliases, setAliases] = useState(false);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const words = nameKey(query).split(" ");
  const matching = rows.filter(item => {
    if (kind && kind !== changeKind(item)) return false;
    if (aliases && !item.before?.alias && !item.after?.alias) return false;
    const text = nameKey([item.before, item.after].flatMap(row =>
      row ? [factTypeLabel(row.fact_type), row.code, row.label, row.alias, row.unit] : []).join(" "));
    return words.every(word => text.includes(word));
  });
  const total = Math.ceil(matching.length / csvRowsPerPage);
  return (
    <>
      <div className={styles.filters}>
        <TextInput label="Поиск в изменениях" placeholder="Название, синоним или код" value={query}
          leftSection={<IconSearch size={16} />} onChange={event => { setQuery(event.currentTarget.value); setPage(1); }} />
        <Select label="Изменения" placeholder="Все изменения" clearable value={kind}
          data={Object.entries(changes).map(([value, { label }]) => ({ value, label }))}
          onChange={value => { setKind(value); setPage(1); }} />
      </div>
      <Group justify="space-between" gap="xs">
        <Checkbox label="Только синонимы" checked={aliases} onChange={event => { setAliases(event.currentTarget.checked); setPage(1); }} />
        <Text c="dimmed" size="sm" role="status">Найдено изменений — {matching.length} из {rows.length}</Text>
      </Group>
      {matching.length > 0 && <Paper ref={listTop} tabIndex={-1} withBorder>
        {matching.slice((page - 1) * csvRowsPerPage, page * csvRowsPerPage).map((item, index) => {
          const change = changes[changeKind(item)];
          return <div key={index} className={styles.csvLine}>
            <Badge variant="light" color={change.color}>{change.label}</Badge>
            <SimpleGrid cols={{ base: 1, sm: item.before && item.after ? 2 : 1 }} spacing="xs">
              {item.before && <div>
                {item.after && <Text size="xs" c="dimmed">Было</Text>}
                <CsvTerm row={item.before} />
              </div>}
              {item.after && <div>
                {item.before && <Text size="xs" c="dimmed">Стало</Text>}
                <CsvTerm row={item.after} />
              </div>}
            </SimpleGrid>
          </div>;
        })}
      </Paper>}
      {total > 1 && <PageNavigation returnTo={listTop} total={total} value={page} onChange={setPage} />}
    </>
  );
}
