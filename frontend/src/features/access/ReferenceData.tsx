import {
  Alert, Button, FileInput, Group, Loader, Modal, Paper, Select, Stack, Text,
  TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload, IconPlus, IconSearch, IconUpload } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { http } from "../../api/client";
import { formatDateTime, nameKey } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { downloadFile } from "../terminology/csv";

const url = "/api/admin/reference-data";
const dictionaries = [
  { value: "document_type", label: "Виды документов" },
  { value: "specialty", label: "Специальности" },
];
const pageSize = 12;
type Snapshot = { label: string; description: string | null; version: number; actor: string | null; at: string | null };
type Entry = Snapshot & { code: string; history: Snapshot[] };
type Dialog = { mode: "add" | "csv" } | { mode: "edit" | "history"; entry: Entry };
type Source = string | { code: string; label: string; description: string; version: number };
type Preview = {
  token: string | null;
  unchanged: number;
  errors: string[];
  rows: { line: number; code: string; label: string; description: string | null; before: Snapshot | null }[];
};

export function ReferenceData() {
  const [kind, setKind] = useState(dictionaries[0].value);
  return (
    <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
      <Title order={3} size="h4">Служебные справочники</Title>
      <Text size="sm" c="dimmed">
        Подписи используются в том числе в старых документах. Сохраняйте смысл кода.
        Для другого значения добавьте новую запись.
      </Text>
      <Dictionary key={kind} kind={kind} changeKind={setKind} />
    </Stack>
  );
}

function Dictionary({ kind, changeKind }: { kind: string; changeKind: (value: string) => void }) {
  const [dialog, open] = useState<Dialog>();
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLParagraphElement>(null);
  const list = useQuery({
    queryKey: ["admin", "reference-data", kind],
    queryFn: () => http.get<Entry[]>(url + "?kind=" + kind),
  });
  const download = useMutation({
    mutationFn: () => downloadFile(url + "/export.csv?kind=" + kind, kind + ".csv"),
  });
  const query = nameKey(search);
  const matches = (list.data ?? []).filter(row =>
    (filter === "all" || (filter === "local") === !!row.actor)
    && nameKey([row.code, row.label, row.description].join(" ")).includes(query));
  const pages = Math.ceil(matches.length / pageSize);
  const current = Math.min(page, pages || 1);
  return <>
    <Group gap="xs" align="end">
      <Select label="Справочник" data={dictionaries} value={kind} allowDeselect={false}
        onChange={value => value && changeKind(value)} style={{ flex: "1 1 220px" }} />
      <TextInput label="Поиск" placeholder="Код, подпись, описание" leftSection={<IconSearch size={16} />}
        value={search} style={{ flex: "2 1 280px" }}
        onChange={event => { setSearch(event.currentTarget.value); setPage(1); }} />
      <Select label="Источник" value={filter} allowDeselect={false} style={{ flex: "1 1 190px" }}
        onChange={v => { setFilter(v ?? "all"); setPage(1); }}
        data={[{ value: "all", label: "Все записи" }, { value: "base", label: "Из поставки" },
          { value: "local", label: "Администратор" }]} />
    </Group>
    <Group gap="xs">
      <Button leftSection={<IconPlus size={16} />} onClick={() => open({ mode: "add" })}>Добавить</Button>
      <Button variant="light" leftSection={<IconUpload size={16} />}
        onClick={() => open({ mode: "csv" })}>Загрузить CSV</Button>
      <Button variant="default" leftSection={<IconDownload size={16} />} loading={download.isPending}
        onClick={() => download.mutate()}>Выгрузить CSV</Button>
      <Button variant="subtle" loading={list.isFetching} onClick={() => void list.refetch()}>Обновить</Button>
    </Group>
    {download.error && <Alert color="red">{download.error.message}</Alert>}
    {list.error && <Alert color="red">{list.error.message}</Alert>}
    {list.isPending && <Loader size="sm" />}
    {list.data && <Text ref={listTop} tabIndex={-1} size="sm" c="dimmed">{matches.length
      ? "Найдено " + matches.length + " из " + list.data.length : "По заданным условиям записей нет"}</Text>}
    {matches.slice((current - 1) * pageSize, current * pageSize).map(row => (
      <Paper key={row.code} withBorder p="sm">
        <Group justify="space-between" gap="xs">
          <Stack gap={2} style={{ flex: "1 1 340px", minWidth: 0 }}>
            <Text fw={600}>{row.label}</Text>
            <Text size="sm" c="dimmed">{row.code} · Версия {row.version} · {row.actor ?? "Из поставки"}</Text>
            {row.description && <Text size="sm">{row.description}</Text>}
          </Stack>
          <Group gap="xs">
            {row.history.length > 0 && <Button variant="subtle" size="xs"
              onClick={() => open({ mode: "history", entry: row })}>История</Button>}
            <Button size="xs" variant="default" onClick={() => open({ mode: "edit", entry: row })}>Изменить</Button>
          </Group>
        </Group>
      </Paper>
    ))}
    {pages > 1 && <PageNavigation returnTo={listTop} value={current} total={pages} onChange={setPage} />}
    {dialog && <Editor kind={kind} dialog={dialog} close={() => open(undefined)}
      saved={() => { open(undefined); setPage(1); setSearch(""); setFilter("all"); }} />}
  </>;
}

function Editor({ kind, dialog, close, saved }: {
  kind: string; dialog: Dialog; close: () => void; saved: () => void;
}) {
  const client = useQueryClient();
  const mobile = useIsMobile();
  const entry = "entry" in dialog ? dialog.entry : undefined;
  const [code, setCode] = useState(entry?.code ?? "");
  const [label, setLabel] = useState(entry?.label ?? "");
  const [description, setDescription] = useState(entry?.description ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLParagraphElement>(null);
  const csv = dialog.mode === "csv";
  const check = useMutation({
    mutationFn: async (version?: Snapshot) => {
      let source: Source;
      if (csv) {
        if (!file || file.size > 4_000_000) throw new Error("Выберите CSV до 4 МБ.");
        try {
          source = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
        } catch {
          throw new Error("Не удалось прочитать файл. Сохраните CSV в кодировке UTF-8.");
        }
      } else {
        source = { code, version: entry?.version ?? 0, label: version?.label ?? label,
          description: version ? version.description ?? "" : description };
      }
      const result = await http.post<Preview>(url + "/preview", { kind, source });
      return { ...result, source };
    },
  });
  const plan = check.data;
  const apply = useMutation({
    mutationFn: () => http.post<{ saved: number }>(url + "/apply", { kind, source: plan?.source, token: plan?.token }),
    onSuccess: result => {
      void client.invalidateQueries({ queryKey: ["admin", "reference-data", kind] });
      notifications.show({ message: "Сохранено записей — " + result.saved, color: "teal" });
      saved();
    },
  });
  const busy = check.isPending || apply.isPending;
  const title = { add: "Новая запись", csv: "Загрузка CSV", edit: "Изменение записи", history: "История записи" };
  const pages = Math.ceil((plan?.rows.length ?? 0) / pageSize);
  return (
    <Modal opened size="lg" fullScreen={mobile} title={plan?.token ? "Подтвердите изменения" : title[dialog.mode]}
      onClose={() => { if (!busy) close(); }} withCloseButton={!busy}>
      <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
        <Text fw={600}>{dictionaries.find(d => d.value === kind)?.label}{entry && " · " + entry.code}</Text>
        {plan?.token ? <>
          {csv && <Text ref={listTop} tabIndex={-1} size="sm">Изменений — {plan.rows.length}. Без изменений — {plan.unchanged}.
            Пропущенные в файле коды сохранятся.</Text>}
          {plan.rows.slice((page - 1) * pageSize, page * pageSize).map(row => (
            <Paper key={row.code} p="sm" withBorder>
              <Text c="dimmed" size="sm">{csv && "Строка " + row.line + " · "}{row.code} · {row.before ? "Правка" : "Добавление"}</Text>
              {row.before && <Text size="sm">Было — {row.before.label} · {row.before.description || "без описания"}</Text>}
              <Text size="sm" fw={600}>Будет — {row.label} · {row.description || "без описания"}</Text>
            </Paper>
          ))}
          {pages > 1 && <PageNavigation returnTo={listTop} value={page} total={pages} onChange={setPage} />}
        </> : csv ? <>
          <Text size="sm">Возьмите за образец выгрузку этого справочника. Для новой записи оставьте version пустой,
            для правки сохраните код и версию. Строки, которых нет в файле, останутся в системе.</Text>
          <Text size="sm" c="dimmed">kind;code;label;description;version · В поле kind укажите {kind}.</Text>
          <FileInput label="Файл CSV" placeholder="Выберите файл" description="UTF-8, до 4 МБ и 1000 строк"
            accept=".csv" value={file} disabled={busy} onChange={f => { setFile(f); check.reset(); }} />
        </> : dialog.mode === "history" ? <>
          <Text size="sm">Возврат создаст новую версию. Текущая останется в истории.</Text>
          {[dialog.entry, ...dialog.entry.history.slice().reverse()].map(v => (
            <Paper p="sm" withBorder key={v.version}>
              <Text c="dimmed" size="sm">Версия {v.version} · {v.actor ?? "Из поставки"}{v.at && " · " + formatDateTime(v.at)}</Text>
              <Text fw={600}>{v.label}</Text>
              {v.description && <Text size="sm">{v.description}</Text>}
              {v.version === dialog.entry.version ? <Text size="sm" c="teal">Текущая</Text> :
                <Button size="xs" mt="xs" variant="light" disabled={busy} onClick={() => check.mutate(v)}>Вернуть эту версию</Button>}
            </Paper>
          ))}
        </> : <>
          {!entry && <TextInput required label="Код" description="Начните с буквы. Допустимы a–z, цифры и _. Код нельзя изменить."
            disabled={busy} value={code} maxLength={128} onChange={e => setCode(e.currentTarget.value)} />}
          <TextInput required label="Подпись" maxLength={200} disabled={busy} value={label}
            onChange={e => setLabel(e.currentTarget.value)} />
          <TextInput label="Описание" maxLength={1000} disabled={busy} value={description}
            onChange={e => setDescription(e.currentTarget.value)} />
        </>}
        {check.error && <Alert color="red">{check.error.message}</Alert>}
        {plan && !plan.token && (plan.errors.length ? <Alert color="red" title="Исправьте ошибки перед сохранением">
          {plan.errors.map((error, i) => <Text key={i} size="sm">{error}</Text>)}
        </Alert> : <Alert>Изменений нет</Alert>)}
        {apply.error && <Alert color="red">{apply.error.message}</Alert>}
        <Group justify="flex-end" gap="xs">
          {plan?.token ? <>
            <Button variant="default" disabled={busy}
              onClick={() => { apply.reset(); check.reset(); setPage(1); }}>Назад</Button>
            <Button loading={apply.isPending} disabled={apply.isError} onClick={() => apply.mutate()}>Сохранить</Button>
          </> : <>
            <Button variant="default" disabled={busy} onClick={close}>Отмена</Button>
            {dialog.mode !== "history" && <Button loading={check.isPending}
              disabled={csv ? !file : !code.trim() || !label.trim()} onClick={() => check.mutate(undefined)}>Проверить</Button>}
          </>}
        </Group>
      </Stack>
    </Modal>
  );
}
