import { Alert, Badge, Button, FileButton, Group, Loader, Modal, Paper, Stack, Tabs, Text, TextInput, Title } from "@mantine/core";
import { IconClipboardList, IconDownload, IconEdit, IconHistory, IconPlus, IconSearch, IconUpload } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { http } from "../../api/client";
import { formatDateTime, nameKey } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { downloadFile } from "../terminology/csv";
import { InstrumentEditor } from "./InstrumentEditor";
import { readWorkingCopy } from "./workingCopy";
import { ItemList, ReviewList } from "./InstrumentLists";
import {
  answerText, detailUrl, differences, getDetail, itemCount, scoringLabel, url,
  type Draft, type Instrument, type Summary, type Version,
} from "./instruments";
import styles from "./Instruments.module.css";

function VersionInfo({ entry }: { entry: Version }) {
  return <Stack gap={2} miw={0}>
    <Text size="sm">{entry.reason}</Text>
    <Text size="xs" c="dimmed">
      {entry.author}{entry.created_at && " · " + formatDateTime(entry.created_at)}
    </Text>
  </Stack>;
}

export function InstrumentsPage() {
  const expert = useUser().role === "expert";
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const code = params.get("code");
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<Draft>();
  const list = useQuery({ queryKey: ["instruments"], queryFn: () => http.get<Summary[]>(url) });
  const rows = list.data?.filter(item => nameKey(item.name + " " + item.code).includes(nameKey(query)));
  const upload = useMutation({
    mutationKey: ["instrument-upload", code],
    mutationFn: async (file: File): Promise<Draft> => {
      if (file.name.toLowerCase().endsWith(".json")) {
        const { form, version, reason } = await readWorkingCopy(file);
        const base = list.data?.some(item => item.code === form.code) ? await getDetail(form.code) : undefined;
        if (version && !base) throw new Error("В этой библиотеке нет исходного опросника. Обновите список шкал.");
        return { payload: form, base, workingCopy: { version, reason } };
      }
      const form = new FormData();
      form.append("file", file, "instrument.csv");
      const payload = await http.postForm<Instrument>(url + "/import", form);
      const base = list.data?.some(item => item.code === payload.code) ? await getDetail(payload.code) : undefined;
      return { payload, base, imported: true };
    },
  });
  const close = () => setParams({}, { replace: true });
  return <Stack gap="md" miw={0}>
    <Group justify="space-between">
      <Group gap="xs" wrap="nowrap" miw={0}>
        <IconClipboardList size={24} color="var(--accent)" aria-hidden style={{ flexShrink: 0 }} />
        <Title order={1} size="h2">Справочник опросников</Title>
      </Group>
      {expert && <Group gap="xs">
        <FileButton accept=".csv,text/csv,.json,application/json" onChange={file => {
          if (file) upload.mutate(file, { onSuccess: setDraft });
        }}>
          {props => <Button {...props} variant="default" leftSection={<IconUpload size={16} />}
            loading={upload.isPending} disabled={!list.data}>Открыть CSV или черновик</Button>}
        </FileButton>
        <Button leftSection={<IconPlus size={16} />} disabled={upload.isPending || !list.data}
          onClick={() => {
            upload.reset();
            setDraft({ payload: { name: "", code: "", items: [""], answers: [], scoring: null } });
          }}>
          Создать опросник
        </Button>
      </Group>}
    </Group>
    <Text size="sm" c="dimmed">
      Формулировки и шкалы для обработки новых анкет. У сохранённых измерений остаётся исходная версия опросника.
      {expert && " Для загрузки правок используйте CSV из карточки опросника без данных пациентов."}
    </Text>
    {upload.error && <Alert color="red" title="Не удалось открыть файл" withCloseButton onClose={upload.reset}>
      {upload.error.message}</Alert>}
    {list.isLoading && <Loader size="sm" aria-label="Загружаем справочник" />}
    {list.error && <Alert color="red" title="Не удалось загрузить справочник">
      {list.error.message}
      <Button mt="xs" display="block" size="xs" onClick={() => void list.refetch()}>Повторить</Button>
    </Alert>}
    {!!list.data?.length && <TextInput aria-label="Поиск опросника" placeholder="Поиск по названию или коду"
      leftSection={<IconSearch size={16} />} value={query} onChange={e => setQuery(e.currentTarget.value)} />}
    {rows && <Paper withBorder>
      {!rows.length && <Text size="sm" p="md" c="dimmed">
        {list.data?.length ? "Опросники не найдены. Измените запрос." : "Пока нет опубликованных опросников."}
      </Text>}
      {rows.map(item => <div key={item.code} className={styles.row}>
        <Stack gap={4} miw={0}>
          <Group gap="xs">
            <Title order={2} size="h4" miw={0}>{item.name}</Title>
            <Badge color={item.scoring ? "teal" : "gray"}>{scoringLabel(item.scoring)}</Badge>
          </Group>
          <Text size="sm" c="dimmed">{item.code} · {itemCount(item.item_count)} · Версия {item.version}
            {item.created_at && " от " + formatDateTime(item.created_at)}</Text>
        </Stack>
        <Button variant="light" disabled={upload.isPending} aria-label={"Открыть " + item.name}
          onClick={() => setParams({ code: item.code })}>Открыть</Button>
      </div>)}
    </Paper>}
    {draft ? <InstrumentEditor draft={draft} close={() => setDraft(undefined)} published={detail => {
      client.setQueryData(["instruments", detail.payload.code], detail);
      void client.invalidateQueries({ queryKey: ["instruments"] });
      setDraft(undefined);
      setParams({ code: detail.payload.code }, { replace: true });
    }} /> : code && <InstrumentViewer code={code} key={code + ":" + params.get("version")} requested={params.get("version")} close={close}
      edit={expert ? setDraft : undefined} />}
  </Stack>;
}

function InstrumentViewer({ code, requested, close, edit }: {
  code: string; requested: string | null; close: () => void; edit?: (draft: Draft) => void;
}) {
  const mobile = useIsMobile();
  const [, setParams] = useSearchParams();
  const selected = requested === null ? undefined : Number(requested);
  const [tab, setTab] = useState<string | null>("content");
  const current = useQuery({ queryKey: ["instruments", code], queryFn: () => getDetail(code) });
  const base = current.data;
  const archived = selected !== undefined && selected !== base?.version;
  const previous = useQuery({
    queryKey: ["instruments", code, selected], queryFn: () => getDetail(code, selected),
    enabled: !!base && archived,
  });
  const detail = archived ? previous.data : base;
  const download = useMutation({
    mutationKey: ["instrument-download", code, detail?.version],
    mutationFn: (number: number) => downloadFile(detailUrl(code) + "/export?version=" + number, code + "-v" + number + ".csv"),
  });
  const error = current.error || (archived && previous.error);
  const openVersion = (number?: number) => {
    setParams(number === undefined ? { code } : { code, version: String(number) }, { replace: true });
    setTab("content");
  };
  return <Modal opened onClose={close} size="xl" fullScreen={mobile} title="Карточка опросника"
    closeButtonProps={{ "aria-label": "Закрыть карточку" }}>
    {error ? <Alert color="red" title="Не удалось открыть опросник">{error.message}
      <Button display="block" mt="xs" size="xs" onClick={() => base && archived ? openVersion() : void current.refetch()}>
        {base && archived ? "К действующей версии" : "Повторить"}
      </Button>
    </Alert> : !base || !detail ? <Loader size="sm" aria-label="Загружаем версию" /> :
      <Stack gap="sm" key={detail.version}>
        <Group gap="xs">
          <Badge color={archived ? "orange" : "teal"}>{archived ? "Архивная" : "Действующая"} · версия {detail.version}</Badge>
          <Text size="sm" c="dimmed" miw={0}>{code} · {itemCount(detail.payload.items.length)}</Text>
        </Group>
        <Title order={2} size="h3">{detail.payload.name}</Title>
        <VersionInfo entry={detail} />
        {detail.standard_code && (detail.standard
          ? <Text size="sm">LOINC {detail.standard_code} · максимум {detail.standard_score_max}
              {detail.consultation_threshold != null && <> · порог рекомендации консультации {detail.consultation_threshold}</>}
            </Text>
          : <Text size="sm" c="dimmed">Изменённая шкала без стандартного кода LOINC и порога консультации.</Text>)}
        <Group gap="xs">
          {archived && <Button variant="light" onClick={() => openVersion()}>К действующей версии</Button>}
          {edit && <Button leftSection={archived ? <IconHistory size={16} /> : <IconEdit size={16} />}
            onClick={() => edit({ payload: detail.payload, base, restore: archived ? detail.version : undefined })}>
            {archived ? "Восстановить как новую" : "Изменить опросник"}
          </Button>}
          <Button variant="default" leftSection={<IconDownload size={16} />} loading={download.isPending}
            onClick={() => download.mutate(detail.version)}>Скачать CSV</Button>
        </Group>
        {download.error && <Alert color="red">{download.error.message}</Alert>}
        <Tabs value={tab} onChange={setTab} keepMounted={false}>
          <Tabs.List>
            <Tabs.Tab value="content">Содержание</Tabs.Tab>
            <Tabs.Tab value="history">История версий</Tabs.Tab>
            {archived && <Tabs.Tab value="compare">Отличия от действующей</Tabs.Tab>}
          </Tabs.List>
          <Tabs.Panel value="content" pt="md">
            <Stack gap="md">
              <Paper withBorder p="sm">
                <Text fw={600} size="sm" mb="xs">Шкала ответов · {scoringLabel(detail.payload.scoring)}</Text>
                {!detail.payload.answers.length && <Text c="dimmed" size="sm">Варианты ответа не заданы.</Text>}
                <Group gap="xs">
                  {detail.payload.answers.map((a, i) => <Badge key={i} color="gray">{answerText(a)}</Badge>)}
                </Group>
              </Paper>
              <ItemList items={detail.payload.items} />
            </Stack>
          </Tabs.Panel>
          <Tabs.Panel value="history" pt="md">
            <Paper withBorder>
              {base.history.map(v => <div key={v.version} className={styles.row}>
                <Stack gap={4} miw={0}>
                  <Text size="sm" fw={600}>Версия {v.version}{v.version === base.version && " · действующая"}</Text>
                  <VersionInfo entry={v} />
                </Stack>
                <Button variant="default" size="xs" onClick={() => openVersion(v.version)}>Открыть версию {v.version}</Button>
              </div>)}
            </Paper>
          </Tabs.Panel>
          {archived && <Tabs.Panel value="compare" pt="md">
            <ReviewList rows={differences(base.payload, detail.payload)} afterLabel={"Архивная · версия " + detail.version} />
          </Tabs.Panel>}
        </Tabs>
      </Stack>}
  </Modal>;
}
