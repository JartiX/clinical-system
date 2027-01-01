import {
  Alert, Badge, Button, FileInput, Group, Loader, Modal, Paper, Select, Stack,
  Switch, Text, Textarea, TextInput, Title,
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

const url = "/api/admin/document-rules";
const queryKey = ["admin", "document-rules"];
const areas = { name: "Имя файла", text: "Начало текста" };
const modes = { paragraphs: "По абзацам", lines: "По строкам и записям", dated_headers: "По заголовкам визитов" };
const filters = { active: "Действуют", archived: "В архиве", all: "Все правила" };
const options = (values: Record<string, string>) =>
  Object.entries(values).map(([value, label]) => ({ value, label }));
const pageSize = 10;

type Rule = {
  phrase: string; match: keyof typeof areas; splitter: keyof typeof modes;
  doc_type: string | null; specialty: string | null; active: boolean;
};
type Entry = Rule & { rule_id: string; version: number; created_at: string; author: string };
type Catalog = { rules: Entry[]; document_type: Record<string, string>; specialty: Record<string, string> };
type Dialog = { mode: "add" | "csv" } | { mode: "edit" | "history"; entry: Entry };
type Preview = {
  token: string | null; unchanged: number;
  rows: { line: number; before: Entry | null; after: Rule }[];
};
type Result = { matched: boolean; message: string };

function description(row: Rule, catalog: Catalog) {
  return [
    row.doc_type && (catalog.document_type[row.doc_type] ?? row.doc_type),
    row.specialty && (catalog.specialty[row.specialty] ?? row.specialty),
    modes[row.splitter],
  ].filter(Boolean).join(" · ");
}

function Summary({ row, catalog }: { row: Rule; catalog: Catalog }) {
  return <Stack gap={3} style={{ minWidth: 0, flex: "1 1 320px" }}>
    <Group gap="xs">
      <Badge color={row.active ? "teal" : "gray"} variant="light">{row.active ? "Действует" : "В архиве"}</Badge>
      <Text size="sm" c="dimmed">{areas[row.match]}</Text>
    </Group>
    <Text fw={600}>{row.phrase}</Text>
    <Text size="sm">{description(row, catalog)}</Text>
  </Stack>;
}

export function DocumentRules() {
  const [dialog, open] = useState<Dialog>();
  const [query, search] = useState("");
  const [filter, setFilter] = useState("active");
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLParagraphElement>(null);
  const list = useQuery({ queryKey, queryFn: () => http.get<Catalog>(url) });
  const download = useMutation({ mutationFn: () => downloadFile(url + "/export.csv", "document-rules.csv") });
  const catalog = list.data;
  const rows = catalog?.rules.filter(row => (filter === "all" || row.active === (filter === "active"))
    && nameKey([row.phrase, areas[row.match], description(row, catalog)].join(" ")).includes(nameKey(query))) ?? [];
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.min(page, pages || 1);
  return <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
    <Title order={3} size="h4">Распознавание документов</Title>
    <Text size="sm" c="dimmed">
      Правила действуют только при новых загрузках, когда штатный разбор не определил вид документа.
      Таблицы обрабатываются отдельно. При нескольких совпадениях вид выберет врач.
    </Text>
    <Group gap="xs" align="end">
      <TextInput label="Поиск" placeholder="Фраза, вид или специальность" leftSection={<IconSearch size={16} />}
        value={query} onChange={e => { search(e.currentTarget.value); setPage(1); }} style={{ flex: "2 1 260px" }} />
      <Select label="Статус" value={filter} data={options(filters)} allowDeselect={false}
        onChange={v => { if (v) setFilter(v); setPage(1); }} style={{ flex: "1 1 170px" }} />
    </Group>
    <Group gap="xs">
      <Button leftSection={<IconPlus size={16} />} disabled={!catalog}
        onClick={() => open({ mode: "add" })}>Добавить правило</Button>
      <Button variant="light" leftSection={<IconUpload size={16} />} disabled={!catalog}
        onClick={() => open({ mode: "csv" })}>Загрузить CSV</Button>
      <Button variant="default" leftSection={<IconDownload size={16} />} loading={download.isPending}
        onClick={() => download.mutate()}>Выгрузить CSV</Button>
      <Button variant="subtle" loading={list.isFetching} onClick={() => void list.refetch()}>Обновить</Button>
    </Group>
    {download.error && <Alert color="red">{download.error.message}</Alert>}
    {list.error && <Alert color="red">{list.error.message}</Alert>}
    {list.isPending && <Loader size="sm" />}
    {catalog && <>
      {!catalog.rules.length ? <Paper withBorder p="md">
        <Text fw={600}>Пока действуют только штатные правила</Text>
        <Text size="sm" c="dimmed">Например, для нового шаблона ЭЭГ укажите постоянную фразу из имени
          или заголовка и проверьте её на вымышленном примере.</Text>
      </Paper> : <Text ref={listTop} tabIndex={-1} size="sm" c="dimmed">{rows.length
        ? "Найдено " + rows.length + " из " + catalog.rules.length : "По заданным условиям правил нет"}</Text>}
      {rows.slice((current - 1) * pageSize, current * pageSize).map(row =>
        <Paper withBorder p="sm" key={row.rule_id}>
          <Group justify="space-between" gap="xs">
            <Summary row={row} catalog={catalog} />
            <Group gap="xs">
              <Button size="xs" variant="subtle" onClick={() => open({ mode: "history", entry: row })}>
                История · {row.version}
              </Button>
              <Button size="xs" variant="default" onClick={() => open({ mode: "edit", entry: row })}>Изменить</Button>
            </Group>
          </Group>
        </Paper>)}
      {pages > 1 && <PageNavigation returnTo={listTop} total={pages} value={current} onChange={setPage} />}
      {dialog && <Editor dialog={dialog} catalog={catalog} close={() => open(undefined)}
        saved={() => { open(undefined); search(""); setFilter("all"); setPage(1); }} />}
    </>}
  </Stack>;
}

function fields(row: Rule): Rule {
  const { active, phrase, splitter, match, doc_type, specialty } = row;
  return { active, phrase, splitter, match, doc_type, specialty };
}

function Editor({ catalog, dialog, close, saved }: {
  catalog: Catalog; dialog: Dialog; close: () => void; saved: () => void;
}) {
  const client = useQueryClient();
  const mobile = useIsMobile();
  const entry = "entry" in dialog ? dialog.entry : undefined;
  const csv = dialog.mode === "csv";
  const [rule, setRule] = useState<Rule>(entry ? fields(entry) : {
    active: true, phrase: "", match: "name", splitter: "paragraphs", doc_type: null, specialty: null,
  });
  const [name, setName] = useState("");
  const [head, setHead] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLParagraphElement>(null);
  const history = useQuery({
    queryKey: [...queryKey, entry?.rule_id, entry?.version], enabled: dialog.mode === "history",
    queryFn: () => http.get<Entry[]>(url + "/" + entry?.rule_id + "/history"),
  });
  const sourceFor = (value: Rule) => ({
    ...fields(value), rule_id: entry?.rule_id, version: entry?.version ?? 0,
  });
  const trial = useMutation({
    mutationFn: () => http.post<Result>(url + "/trial", {
      rule: sourceFor(rule), name: name || exampleName, head: head || exampleHead,
    }),
  });
  const preview = useMutation({
    mutationFn: async (value?: Rule) => {
      let source;
      if (csv) {
        if (!file || file.size > 1_000_000) throw new Error("Выберите CSV до 1 МБ.");
        try {
          source = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
        } catch {
          throw new Error("Сохраните файл в кодировке UTF-8 и повторите попытку.");
        }
      } else source = sourceFor(value ?? rule);
      return { ...await http.post<Preview>(url + "/preview", { source }), source };
    },
  });
  const plan = preview.data;
  const apply = useMutation({
    mutationFn: () => http.post<{ saved: number }>(url + "/apply", { source: plan?.source, token: plan?.token }),
    onSuccess: result => {
      void client.invalidateQueries({ queryKey });
      notifications.show({ message: "Правил сохранено — " + result.saved, color: "teal" });
      saved();
    },
  });
  const busy = preview.isPending || apply.isPending || trial.isPending;
  const visits = rule.splitter === "dated_headers";
  const valid = !!rule.phrase.trim() && (visits || !!rule.doc_type);
  const exampleName = rule.match === "name" ? (rule.phrase.trim() || "Протокол ЭЭГ") + "_демо.txt" : "Демо.txt";
  const exampleHead = rule.match === "text" ? rule.phrase.trim() || "Протокол ЭЭГ" : "Тестовый документ";
  const title = { add: "Новое правило", edit: "Изменение правила", history: "История правила", csv: "Загрузка правил" };
  function update(patch: Partial<Rule>) {
    trial.reset(); preview.reset(); setRule({ ...rule, ...patch });
  }
  return <Modal opened size="lg" fullScreen={mobile} withCloseButton={!busy} onClose={() => { if (!busy) close(); }}
    title={plan?.token ? "Подтвердите изменения" : title[dialog.mode]}>
    <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
      {plan?.token ? <>
        <Text ref={listTop} tabIndex={-1} size="sm">Изменения затронут только новые загрузки.{csv &&
          " Изменений — " + plan.rows.length + ". Без изменений — " + plan.unchanged + "."}</Text>
        {plan.rows.slice((page - 1) * pageSize, page * pageSize).map(change =>
          <Paper withBorder p="sm" key={change.line}>
            {csv && <Text size="sm" c="dimmed">Строка {change.line}</Text>}
            {change.before && <>
              <Text size="sm" mb={4}>Было · Версия {change.before.version}</Text>
              <Summary row={change.before} catalog={catalog} />
            </>}
            <Text size="sm" mt={change.before ? "sm" : 0} mb={4}>{change.before ? "Будет" : "Новое правило"}</Text>
            <Summary row={change.after} catalog={catalog} />
          </Paper>)}
        {plan.rows.length > pageSize && <PageNavigation returnTo={listTop} total={Math.ceil(plan.rows.length / pageSize)}
          value={page} onChange={setPage} />}
      </> : csv ? <>
        <Text size="sm">Используйте выгрузку как шаблон. Для нового правила оставьте rule_id и version пустыми.
          Пропущенные строки сохранятся. Не включайте сведения пациентов.</Text>
        <Text size="sm" c="dimmed">match — name или text. splitter — paragraphs, lines или dated_headers.
          active — 1 для включения, 0 для архива. Для dated_headers оставьте doc_type и specialty пустыми,
          в остальных случаях укажите коды из справочников.</Text>
        <FileInput label="Файл CSV" accept=".csv" description="UTF-8, до 1 МБ и 500 строк"
          disabled={busy} value={file} onChange={v => { setFile(v); preview.reset(); }} />
      </> : dialog.mode === "history" ? <>
        <Text size="sm">Возврат создаст новую версию. Предыдущие останутся в истории.</Text>
        {history.isPending && <Loader size="sm" />}
        {history.error && <Alert color="red">{history.error.message}</Alert>}
        {history.data?.map(row => <Paper withBorder p="sm" key={row.version}>
          <Text mb="xs" size="sm" c="dimmed">Версия {row.version} · {row.author} · {formatDateTime(row.created_at)}</Text>
          <Summary row={row} catalog={catalog} />
          {row.version < dialog.entry.version && <Button variant="light" mt="xs" size="xs" disabled={busy}
            onClick={() => preview.mutate(row)}>Вернуть эту версию</Button>}
        </Paper>)}
      </> : <>
        <Group align="end" gap="xs">
          <Select label="Где искать" data={options(areas)} allowDeselect={false} value={rule.match}
            style={{ flex: "1 1 165px" }} disabled={busy}
            onChange={v => { if (v) { update({ match: v as Rule["match"] }); setHead(""); setName(""); } }} />
          <TextInput required label="Фраза без личных данных" placeholder="Протокол ЭЭГ" value={rule.phrase}
            style={{ flex: "2 1 240px" }} maxLength={120} disabled={busy} onChange={e => update({ phrase: e.currentTarget.value })} />
        </Group>
        <Text size="sm" c="dimmed">{rule.match === "name" ? "В имени без расширения." : "В одной из первых пяти непустых строк."}
          {" "}Ищем целые слова от трёх букв, без учёта регистра. Подчёркивание заменяет пробел.</Text>
        <Select label="Как разбирать документ" data={options(modes)} allowDeselect={false} value={rule.splitter}
          disabled={busy} onChange={v => v && update({ splitter: v as Rule["splitter"],
            ...(v === "dated_headers" ? { doc_type: null, specialty: null } : {}) })} />
        {visits ? <Text size="sm">Вид и специальность определяются для каждого визита по заголовку,
          например «20250115_Невролог». Нераспознанные фрагменты проверит врач.</Text> :
          <Group align="end" gap="xs">
            <Select searchable required label="Вид документа" placeholder="Выберите вид" disabled={busy}
              data={options(catalog.document_type)} value={rule.doc_type} style={{ flex: "1 1 230px" }}
              onChange={v => update({ doc_type: v })} />
            <Select searchable clearable label="Специальность" placeholder="Без специальности" disabled={busy}
              data={options(catalog.specialty)} value={rule.specialty} style={{ flex: "1 1 200px" }}
              onChange={v => update({ specialty: v })} />
          </Group>}
        <Switch label={rule.active ? "Применять при новых загрузках" : "В архиве · правило не применяется"}
          checked={rule.active} disabled={busy} onChange={e => update({ active: e.currentTarget.checked })} />
        <Paper p="sm" withBorder>
          <Stack gap="xs">
            <Text fw={600} size="sm">Проверка на вымышленном примере</Text>
            <Text size="sm" c="dimmed">Оставьте поля пустыми для примера из подсказок.
              Не вводите данные пациентов. Пример не сохраняется.</Text>
            <TextInput label="Имя файла" maxLength={250} placeholder={exampleName} disabled={busy} value={name}
              onChange={e => { trial.reset(); setName(e.currentTarget.value); }} />
            <Textarea label="Начало текста" maxLength={1500} placeholder={exampleHead} disabled={busy} value={head}
              onChange={e => { trial.reset(); setHead(e.currentTarget.value); }} />
            <Group><Button size="xs" variant="light" disabled={!valid || busy} loading={trial.isPending}
              onClick={() => trial.mutate()}>Проверить пример</Button></Group>
            {trial.data && <Alert color={trial.data.matched ? "teal" : "orange"}>{trial.data.message}</Alert>}
            {trial.error && <Alert color="red">{trial.error.message}</Alert>}
          </Stack>
        </Paper>
      </>}
      {plan && !plan.token && <Alert>Изменений нет</Alert>}
      {preview.error && <Alert color="red">{preview.error.message}</Alert>}
      {apply.error && <Alert color="red">{apply.error.message}</Alert>}
      <Group justify="flex-end" gap="xs">
        {plan?.token ? <>
          <Button variant="default" disabled={busy} onClick={() => { setPage(1); preview.reset(); apply.reset(); }}>Назад</Button>
          <Button loading={apply.isPending} disabled={apply.isError} onClick={() => apply.mutate()}>Сохранить</Button>
        </> : <>
          <Button variant="default" disabled={busy} onClick={close}>Закрыть</Button>
          {dialog.mode !== "history" && <Button loading={preview.isPending} disabled={busy || (csv ? !file : !valid)}
            onClick={() => preview.mutate(undefined)}>Проверить изменения</Button>}
        </>}
      </Group>
    </Stack>
  </Modal>;
}
