import {
  Accordion, Alert, Badge, Button, Checkbox, Code, Group, Modal, Paper, Select, Stack, Text,
  Textarea, TextInput, Title,
} from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import { notifications } from "@mantine/notifications";
import { IconDownload, IconFileTypeCsv, IconHistory, IconSearch, IconUpload } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { ApiError, http } from "../../api/client";
import { nameKey, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { CsvHistory } from "./CsvHistory";
import { CsvTerm } from "./CsvTerm";
import {
  csvForm, csvRowsPerPage, downloadCsv, importsKey, importsUrl, previewStatus,
  type Batch, type CsvEdits, type CsvValues, type Preview, type PreviewRow, type PreviewStatus,
} from "./csv";
import { factTypeOptions, refreshTerminology } from "./terminology";
import styles from "./Terminology.module.css";

type Props = {
  active: boolean;
  expert: boolean;
  batchId: string | null;
  setBatchId: (value: string | null) => void;
};

const maxSize = 2 * 1024 * 1024;
const csvTypes = { "text/csv": [".csv"] };
const columnNames = ["fact_type", "label", "code", "unit", "alias"];

export function CsvWorkspace({ active, expert, batchId, setBatchId }: Props) {
  const [view, setView] = useState<"import" | "history">("import");
  const section = batchId ? "history" : view;
  const download = useMutation({ mutationFn: (kind: "export" | "template" | "parts") => downloadCsv(kind) });
  const openBatch = (id: string | null) => {
    setView("history");
    setBatchId(id);
  };

  return (
    <Stack gap="lg">
      <Group gap="xs" className={styles.csvTools}>
        <Button size="sm" variant={section === "import" ? "light" : "subtle"}
          aria-pressed={section === "import"} leftSection={<IconUpload size={16} />}
          onClick={() => { setView("import"); setBatchId(null); }}>Загрузка CSV</Button>
        <Button size="sm" variant={section === "history" ? "light" : "subtle"}
          aria-pressed={section === "history"} leftSection={<IconHistory size={16} />}
          onClick={() => openBatch(batchId)}>История импорта</Button>
        <Button className={styles.csvExport} size="sm" variant="default" leftSection={<IconDownload size={16} />}
          loading={download.isPending && download.variables === "export"} disabled={download.isPending}
          onClick={() => download.mutate("export")}>Выгрузить актуальный словарь</Button>
        <Button size="sm" variant="subtle" disabled={download.isPending}
          loading={download.isPending && download.variables === "parts"}
          onClick={() => download.mutate("parts")}>CSV по частям (ZIP)</Button>
      </Group>
      {download.error && <Alert color="red" title="Не удалось скачать CSV">{download.error.message}</Alert>}
      <div hidden={section !== "import"}>
        <Stack gap="md">
          <Group justify="space-between" align="flex-start">
            <Stack gap={4} className={styles.csvIntro}>
              <Title order={3} size="h4">Импорт предложений</Title>
              <Text c="dimmed" size="sm">Проверьте строки перед отправкой на утверждение эксперту.</Text>
            </Stack>
            <Button size="sm" variant="default" leftSection={<IconDownload size={16} />}
              loading={download.isPending && download.variables === "template"} disabled={download.isPending}
              onClick={() => download.mutate("template")}>Скачать шаблон</Button>
          </Group>
          <Accordion variant="contained">
            <Accordion.Item value="format">
              <Accordion.Control>Как заполнить шаблон</Accordion.Control>
              <Accordion.Panel>
                <Stack gap="xs">
                  <Text size="sm">Обязательны тип и название. Можно использовать заголовки на русском — тип, название, код, единица, синоним.</Text>
                  <Code className={styles.csvHeader}>fact_type<wbr />;label<wbr />;code<wbr />;unit<wbr />;alias</Code>
                  <Text size="sm"><b>fact_type</b> — диагноз, симптом, событие, измерение или препарат.
                    Можно заполнить по-английски — diagnosis, symptom, event, measurement, medication.</Text>
                  <Text size="sm"><b>label</b> — название понятия. Если заполнен <b>alias</b>, строка предлагает
                    синоним к понятию из словаря или из этого же CSV. Каждый синоним занимает отдельную строку.</Text>
                  <Text size="sm"><b>code</b> — код понятия, <b>unit</b> — единица измерения. Оба поля можно оставить
                    пустыми. Перед утверждением нового диагноза эксперт сверит код МКБ-10.</Text>
                  <Text size="sm" c="dimmed">До 2 МиБ и 2 000 записей. Кодировка UTF-8 или Windows-1251.
                    Разделитель — точка с запятой, запятая или табуляция.</Text>
                  <Text size="sm">Для переноса большого словаря выберите «CSV по частям (ZIP)».
                    Распакуйте архив и загружайте файлы по порядку, после проверки предыдущей части экспертом.</Text>
                </Stack>
              </Accordion.Panel>
            </Accordion.Item>
          </Accordion>
          <CsvImport active={active && section === "import"} onImported={openBatch} />
        </Stack>
      </div>
      {section === "history" && <CsvHistory expert={expert} batchId={batchId} select={openBatch} />}
    </Stack>
  );
}

function CsvImport({ active, onImported }: { active: boolean; onImported: (id: string) => void }) {
  const client = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [values, setValues] = useState<Record<number, CsvValues>>({});
  const [excluded, setExcluded] = useState<Record<number, CsvValues>>({});
  const [restored, setRestored] = useState<Record<number, CsvValues>>({});
  const [checked, setChecked] = useState<{ data: Preview; edits: CsvEdits } | null>(null);
  const edits: CsvEdits = { ...values };
  for (const key of Object.keys(excluded)) edits[Number(key)] = null;
  const [editing, setEditing] = useState<{ line: number; values: CsvValues } | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [replace, setReplace] = useState<{ source: File | null } | null>(null);
  const mobile = useIsMobile();
  const preview = useMutation({
    mutationFn: ({ source, edits }: { source: File; edits: CsvEdits }) =>
      http.postForm<Preview>(importsUrl + "/preview", csvForm(source, edits)),
    onSuccess: (data, input) => setChecked({ data, edits: input.edits }),
  });
  const submit = useMutation({
    mutationFn: ({ source, token, edits }: { source: File; token: string; edits: CsvEdits }) => {
      const body = csvForm(source, edits);
      body.append("token", token);
      body.append("confirmed", "true");
      return http.postForm<Batch>(importsUrl, body);
    },
    onSuccess: batch => {
      setFile(null);
      setConfirmed(false);
      setValues({});
      setExcluded({});
      setRestored({});
      setChecked(null);
      preview.reset();
      void client.invalidateQueries({ queryKey: importsKey, exact: true });
      void refreshTerminology(client);
      notifications.show({ color: "teal", message: "Партия отправлена на проверку" });
      onImported(batch.id);
    },
  });
  const busy = preview.isPending || submit.isPending;
  const resetPreview = preview.reset;
  const resetSubmit = submit.reset;
  const loadFile = useCallback((source: File | null) => {
    setFile(source);
    setConfirmed(false);
    setValues({});
    setExcluded({});
    setRestored({});
    setChecked(null);
    resetPreview();
    resetSubmit();
    setFileError(null);
  }, [resetPreview, resetSubmit]);
  const selectFile = useCallback((files: File[]) => {
    if (busy) return;
    const [source] = files;
    if (files.length > 1) return setFileError("Загрузите один CSV-файл за раз.");
    if (source && !/\.csv$/i.test(source.name) && source.type !== "text/csv") {
      return setFileError("Выберите файл с расширением .csv.");
    }
    if (source && (!source.size || source.size > maxSize)) {
      return setFileError(source.size ? "Размер CSV превышает 2 МиБ." : "CSV-файл пуст.");
    }
    if (checked || Object.keys(values).length || Object.keys(excluded).length) {
      setReplace({ source: source ?? null });
      return;
    }
    loadFile(source ?? null);
  }, [busy, checked, excluded, loadFile, values]);

  useEffect(() => {
    if (!active || busy || editing || pasteOpen || replace) return;
    const paste = (event: ClipboardEvent) => {
      const target = event.target;
      if (event.defaultPrevented || (
        target instanceof HTMLElement && (target.isContentEditable || target.closest("input, textarea, select"))
      )) return;
      const files = Array.from(event.clipboardData?.files ?? []);
      if (!files.length) return;
      event.preventDefault();
      selectFile(files);
    };
    document.addEventListener("paste", paste);
    return () => document.removeEventListener("paste", paste);
  }, [active, busy, editing, pasteOpen, replace, selectFile]);

  const stale = submit.error instanceof ApiError && submit.error.status === 409;
  const dirty = checked && JSON.stringify(checked.edits) !== JSON.stringify(edits);
  const rows = checked?.data.rows;
  const proposed = rows?.filter(row => row.status === "new").length ?? 0;
  const blocked = rows?.some(row => row.status === "conflict" || row.status === "invalid");

  return (
    <Stack gap="md">
      <Paper withBorder p={{ base: "sm", sm: "md" }}>
        <Stack gap="sm">
          <Dropzone aria-label="Выбрать CSV-файл" accept={csvTypes} onDrop={selectFile} multiple={false}
            disabled={busy} onReject={items => selectFile(items.map(item => item.file))}>
            <Group gap="sm" justify="center" className={styles.csvDrop}>
              <IconFileTypeCsv size={25} aria-hidden />
              <Stack gap={2}>
                <Text fw={600} size="sm">Выберите CSV-файл</Text>
                <Text c="dimmed" size="sm">Можно перетащить файл сюда или вставить через Ctrl+V.</Text>
              </Stack>
            </Group>
          </Dropzone>
          <Group>
            <Button size="xs" variant="subtle" disabled={busy} onClick={() => setPasteOpen(true)}>
              Вставить данные из таблицы
            </Button>
          </Group>
          {fileError && <Alert color="red" title="Проверьте файл">{fileError}</Alert>}
          {file && (
            <>
              <Group justify="space-between" align="flex-start">
                <Text size="sm" fw={600} className={styles.csvFile}>{file.name}</Text>
                <Button size="xs" variant="subtle" disabled={busy}
                  onClick={() => selectFile([])}>Убрать файл</Button>
              </Group>
              <Checkbox checked={confirmed} disabled={busy}
                label={Object.keys(values).length
                  ? "Я проверил(а) файл и исправления. В них только термины и синонимы без персональных данных."
                  : "Я проверил(а) файл. В нём только термины и синонимы без персональных данных."}
                description="Уберите имена, даты, цитаты из медицинских документов и другие сведения о пациентах."
                onChange={event => {
                  setConfirmed(event.currentTarget.checked);
                  resetSubmit();
                }} />
              <Group>
                <Button loading={preview.isPending} disabled={!confirmed || submit.isPending}
                  variant={rows && !stale ? "default" : "filled"}
                  onClick={() => {
                    resetSubmit();
                    preview.mutate({ source: file, edits });
                  }}>
                  {rows || stale ? "Проверить заново" : "Проверить строки"}
                </Button>
              </Group>
            </>
          )}
          {preview.error && <Alert color="red" title="Не удалось проверить CSV">{preview.error.message}</Alert>}
        </Stack>
      </Paper>
      {rows && file && checked && (
        <Stack gap="sm">
          <PreviewList rows={rows} values={values} restored={restored} excluded={excluded} busy={busy}
            checkedEdits={checked.edits}
            edit={(line, values) => setEditing({ line, values })}
            toggle={(line, row, remove) => {
              const next = { ...excluded };
              if (remove) next[line] = row;
              else {
                setRestored(previous => ({ ...previous, [line]: row }));
                delete next[line];
              }
              setExcluded(next);
            }} />
          {dirty && <Alert color="orange" title="Предпросмотр требует обновления">
            Нажмите «Проверить заново», чтобы проверить изменения и обновить результаты по всем строкам.
          </Alert>}
          {!dirty && blocked && <Alert color="orange" title="Исправьте ошибки перед импортом">
            Исправьте или исключите строки с ошибками и конфликтами, затем проверьте CSV заново. Небезопасные значения скрыты. Сверьте пустые поля с исходной таблицей.
          </Alert>}
          {!dirty && !blocked && !proposed && <Alert color="blue">В файле нет новых предложений для отправки.</Alert>}
          {submit.error && <Alert color={stale ? "orange" : "red"} title="Не удалось отправить партию">
            {submit.error.message} {stale && "Нажмите «Проверить заново» перед повторной отправкой."}
          </Alert>}
          <Group justify="space-between" align="center">
            <Text size="sm" c="dimmed">Дубли будут пропущены. Новые строки появятся в очереди на проверку.</Text>
            <Button loading={submit.isPending}
              disabled={busy || !!dirty || blocked || !proposed || stale || !confirmed || !preview.isSuccess}
              onClick={() => submit.mutate({ source: file, token: checked.data.token, edits })}>
              Отправить на проверку · {proposed}
            </Button>
          </Group>
        </Stack>
      )}
      {editing && <CsvRowEditor line={editing.line} values={editing.values} close={() => setEditing(null)}
        save={row => {
          setValues(previous => ({ ...previous, [editing.line]: row }));
          setConfirmed(false);
          setEditing(null);
        }} />}
      {pasteOpen && <CsvPaste close={() => setPasteOpen(false)} receive={source => {
        setPasteOpen(false);
        selectFile([source]);
      }} />}
      {replace && <Modal opened fullScreen={mobile}
        title={replace.source ? "Заменить выбранный CSV?" : "Убрать выбранный CSV?"}
        closeButtonProps={{ "aria-label": "Закрыть" }} onClose={() => setReplace(null)}>
        <Stack>
          <Text size="sm">Текущий предпросмотр, исправления и исключения строк будут сброшены.</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setReplace(null)}>Оставить текущий</Button>
            <Button color="red" onClick={() => {
              loadFile(replace.source);
              setReplace(null);
            }}>{replace.source ? "Заменить CSV" : "Убрать CSV"}</Button>
          </Group>
        </Stack>
      </Modal>}
    </Stack>
  );
}

function PreviewList({ rows, values, restored, excluded, checkedEdits, busy, edit, toggle }: {
  rows: PreviewRow[];
  values: Record<number, CsvValues>;
  excluded: Record<number, CsvValues>;
  restored: Record<number, CsvValues>;
  checkedEdits: CsvEdits;
  busy: boolean;
  edit: (line: number, row: CsvValues) => void;
  toggle: (line: number, row: CsvValues, remove: boolean) => void;
}) {
  const [status, setStatus] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const listTop = useRef<HTMLDivElement>(null);
  const projected = rows.map(row => {
    const saved = excluded[row.line] ? null : values[row.line];
    const changed = JSON.stringify(saved) !== JSON.stringify(checkedEdits[row.line]);
    const contents = excluded[row.line] ?? (changed ? values[row.line] ?? restored[row.line] : undefined) ?? row;
    const state: PreviewStatus | "changed" = excluded[row.line] ? "excluded" : changed ? "changed" : row.status;
    return { row, contents, state, changed };
  });
  const matching = projected.filter(({ row, contents, state }) => (!status || state === status) &&
    nameKey([row.line, contents.label, contents.alias, contents.code, row.message].join(" ")).includes(nameKey(query)));
  const pages = Math.ceil(matching.length / csvRowsPerPage);
  const currentPage = Math.min(page, Math.max(1, pages));

  return (
    <Stack gap="sm">
      <Title order={4} size="h5">Предпросмотр CSV</Title>
      <Group gap={6}>
        {Object.entries(previewStatus).map(([value, item]) => (
          <Badge key={value} color={item.color} variant="light">
            {item.label} · {projected.filter(row => row.state === value).length}
          </Badge>
        ))}
      </Group>
      <div className={styles.filters}>
        <TextInput value={query} label="Поиск по строкам" placeholder="Номер, название или код"
          leftSection={<IconSearch size={16} />} onChange={event => { setQuery(event.currentTarget.value); setPage(1); }} />
        <Select label="Результат проверки" placeholder="Все строки" value={status} clearable
          data={[
            ...Object.entries(previewStatus).map(([value, { label }]) => ({ value, label })),
            { value: "changed", label: "Изменено" },
          ]}
          onChange={value => { setStatus(value); setPage(1); }} />
      </div>
      <Text size="sm" c="dimmed" role="status">{plural(matching.length, "строка", "строки", "строк")}</Text>
      {matching.length > 0 && <Paper ref={listTop} tabIndex={-1} withBorder className={styles.csvList}>
        {matching.slice((currentPage - 1) * csvRowsPerPage, currentPage * csvRowsPerPage).map(({ row, contents, state, changed }) => (
          <div className={styles.csvLine} key={row.line}>
            <Group gap="xs" justify="space-between">
              <Group gap="xs">
                <Text size="xs" c="dimmed">Строка {row.line}</Text>
                <Badge color={state === "changed" ? "blue" : previewStatus[state].color} variant="light">
                  {state === "changed" ? "Изменено" : previewStatus[state].label}
                </Badge>
              </Group>
              <Group gap={4}>
                {state !== "excluded" && <Button size="xs" variant="subtle" disabled={busy}
                  onClick={() => edit(row.line, contents)}>Исправить</Button>}
                <Button size="xs" color="gray" variant="subtle" disabled={busy}
                  onClick={() => toggle(row.line, contents, state !== "excluded")}>
                  {state === "excluded" ? "Вернуть строку" : "Исключить"}
                </Button>
              </Group>
            </Group>
            <CsvTerm row={contents} />
            {row.message && !changed && <Text size="sm">{row.message}</Text>}
          </div>
        ))}
      </Paper>}
      {pages > 1 && <PageNavigation returnTo={listTop} total={pages} value={currentPage} onChange={setPage} />}
    </Stack>
  );
}

function CsvPaste({ close, receive }: { close: () => void; receive: (source: File) => void }) {
  const mobile = useIsMobile();
  const [text, setText] = useState("");
  const [addHeader, setAddHeader] = useState(false);
  const [tooLarge, setTooLarge] = useState(false);

  return (
    <Modal opened fullScreen={mobile} size="lg" title="Вставить данные из таблицы" onClose={close}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form onSubmit={event => {
        event.preventDefault();
        if (!text.trim()) return;
        const content = addHeader ? columnNames.join("\t") + "\n" + text : text;
        const source = new File([content], "Вставленные строки.csv", { type: "text/csv" });
        if (source.size > maxSize) setTooLarge(true);
        else receive(source);
      }}>
        <Stack>
          <Textarea label="Строки таблицы" description="Скопируйте ячейки из таблицы и вставьте сюда. Колонки разделяются табуляцией."
            value={text} onChange={event => { setText(event.currentTarget.value); setTooLarge(false); }}
            error={tooLarge && "Объём строк превышает 2 МиБ."} autoComplete="off" minRows={6} />
          <Checkbox label="Добавить заголовки из шаблона" checked={addHeader}
            description="Порядок столбцов — fact_type, label, code, unit, alias."
            onChange={event => setAddHeader(event.currentTarget.checked)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>Отмена</Button>
            <Button type="submit" disabled={!text.trim()}>Использовать строки</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function CsvRowEditor({ line, values, close, save }: {
  line: number;
  values: CsvValues;
  close: () => void;
  save: (values: CsvValues) => void;
}) {
  const mobile = useIsMobile();
  const [type, setType] = useState<string | null>(
    factTypeOptions.some(option => option.value === values.fact_type) ? values.fact_type : null,
  );
  const [label, setLabel] = useState(values.label);
  const [code, setCode] = useState(values.code ?? "");
  const [unit, setUnit] = useState(values.unit ?? "");
  const [alias, setAlias] = useState(values.alias ?? "");

  return (
    <Modal opened fullScreen={mobile} title={`Исправить строку ${line}`} onClose={close}
      closeButtonProps={{ "aria-label": "Закрыть" }}>
      <form autoComplete="off" onSubmit={event => {
        event.preventDefault();
        if (type && label.trim()) {
          save({
            fact_type: type, label: label.trim(), code: code.trim() || null,
            unit: unit.trim() || null, alias: alias.trim() || null,
          });
        }
      }}>
        <Stack>
          <Select label="Тип понятия" data={factTypeOptions} value={type} onChange={setType} required />
          <Textarea label="Название понятия" value={label} onChange={event => setLabel(event.currentTarget.value)}
            required maxLength={120} autosize />
          <TextInput label="Код понятия" value={code} onChange={event => setCode(event.currentTarget.value)} />
          <TextInput label="Единица измерения" value={unit} onChange={event => setUnit(event.currentTarget.value)} />
          <Textarea label="Синоним" value={alias} onChange={event => setAlias(event.currentTarget.value)}
            maxLength={120} autosize />
          <Text size="sm" c="dimmed">Используйте только термины и синонимы без сведений о пациентах.</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>Отмена</Button>
            <Button type="submit" disabled={!type || !label.trim()}>Сохранить правку</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
