import { ActionIcon, Alert, Button, Checkbox, Group, Loader, Modal, Paper, Progress, Select, Stack, Text } from "@mantine/core";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { enc, http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, checkStatus, checkUrl, isChecking, scanConsent, useGuidelineChecks, type Report, type SplitRange } from "./guidelineChecks";
import { draftsKey } from "./guidelineDocuments";
import { OriginalPages, type FindingLocations } from "./OriginalPages";
import type { GuidelineWorkspaceRequest } from "./ImportGuidelines";
import styles from "./GuidelineCheckDialog.module.css";
import { Review, findingLabel, type Decision } from "./GuidelineFinding";

type Props = { id: string; point?: string; open: (request: GuidelineWorkspaceRequest) => void; onClose: () => void };

function nextFinding(result: Report, previousKey: string, previousIndex: number) {
  const pending = result.findings.filter(item => !item.decision && !item.observation);
  const index = result.findings.findIndex(item => item.key === previousKey);
  const next = index < 0 ? pending[previousIndex] :
    result.findings.slice(index + 1).find(item => !item.decision && !item.observation);
  return (next ?? pending[0])?.key;
}

const problems: Record<string, string> = {
  too_large: "Слишком много текста для одного запроса",
  no_layer: "Нет текстового слоя. Теперь можно досверить страницу по скану.",
  privacy: "Найдены возможные персональные данные",
  render: "Не удалось получить изображение",
  refused: "Модель отклонила запрос. Проверьте поддержку изображений",
  invalid_response: "Ответ модели не прошёл проверку",
  unavailable: "Сервис недоступен или превышено время ожидания",
  interrupted: "Обработка была прервана",
  access: "Изменились права эксперта",
  edition: "Изменилась редакция",
  draft: "Изменился исходный документ",
  route: "Изменились настройки модели",
  blocked: "Отправка недоступна",
};

function ReportBody({ id, point, open, onClose, report }: Props & { report: Report }) {
  const client = useQueryClient();
  const config = useGuidelineChecks(true).data;
  const [consent, setConsent] = useState("");
  const notes = report.findings.filter(row => row.observation);
  const [initial] = useState(() => {
    if (!point) return !report.pending ? notes.find(f => f.visual_grade) : undefined;
    const related = report.findings.filter(f => f.id === point || f.observation?.point === point);
    return related.find(f => !f.decision && f.kind === "split")
      ?? related.find(f => !f.decision && !f.observation) ?? related[0];
  });
  const [tab, setTab] = useState<"pending" | "decided" | "notes">(
    initial?.observation ? "notes" : initial?.decision ? "decided" : "pending",
  );
  const decided = tab === "decided";
  const [key, setKey] = useState(initial?.key);
  const [failure, setFailure] = useState<number>();
  const [loaded, setLoaded] = useState<{ key: string; pages: number[] }>();
  const choices = tab === "notes" ? notes : report.findings.filter(row => !row.observation && Boolean(row.decision) === decided);
  const row = choices.find(item => item.key === key) ?? choices[0];
  useEffect(() => {
    if (row?.key !== key) setKey(row?.key);
  }, [row?.key, key]);
  useEffect(() => {
    if (tab === "notes" && !notes.length) setTab("pending");
    if (failure && !report.failures[String(failure)]) setFailure(undefined);
  }, [tab, notes.length, failure, report.failures]);
  const index = choices.indexOf(row);
  const page = failure ?? row?.source_page ?? row?.page;
  const pointId = row?.id ?? row?.observation?.point;
  const locations = useQuery({
    queryKey: ["guideline-locations", report.id, row?.key, pointId],
    queryFn: () => http.get<FindingLocations>(checkUrl(report.id) + "/locations/" + enc(row.key)),
    enabled: !failure && !!row && !!(pointId || row.candidate || row.quote),
    staleTime: Infinity, gcTime: 60000, retry: false,
  });
  const end = failure ?? row?.end_page ?? (row?.kind === "page" || row?.kind === "unmatched"
    ? Math.min(row.page + 1, report.pages) : page);
  const complete = report.status === "completed";
  const active = isChecking(report);
  const refresh = () => {
    void client.invalidateQueries({ queryKey: checksKey });
    void client.invalidateQueries({ queryKey: draftsKey });
  };
  const mutation = useMutation({
    mutationKey: ["guideline-review", id, tab, failure, row?.key],
    mutationFn: async (change: Decision | "pause" | "resume" | { action: "draft"; point?: string; split?: SplitRange }) => {
      if (typeof change !== "string" && change.action === "draft") {
        const draft = await http.post<{ id: string }>(checkUrl(id) + "/draft", {});
        await client.invalidateQueries({ queryKey: checksKey });
        return { type: "draft" as const, id: draft.id, point: change.point, page, split: change.split };
      }
      if (typeof change === "string") {
        await http.post(checkUrl(id) + "/control", {
          action: change, confirmed: change === "resume", route_revision: config?.revision,
        });
        setConsent("");
        setFailure(undefined);
        return;
      }
      await client.cancelQueries({ queryKey: [...checksKey, id] });
      const result = await http.post<Report>(checkUrl(id) + "/decision", {
        ...change, key: row.key, draft_version: report.draft_version, updated_at: report.updated_at,
      });
      client.setQueryData([...checksKey, id], result);
      if (change.action === "undo") {
        setTab(result.findings.some(f => f.key === row.key && f.observation) ? "notes" : "pending");
        setKey(row.key);
      } else {
        setKey(nextFinding(result, row.key, index));
      }
    },
    onSettled: refresh,
  });
  const busy = mutation.isPending;
  const editDraft = (point?: string, split?: SplitRange) => {
    // После закрытия отчёта ответ всё ещё обновит кэш, но редактор не откроется.
    mutation.mutate({ action: "draft", point, split }, { onSuccess: draft => { if (draft) open(draft); } });
  };
  const rejected = Object.entries(report.failures);
  const changeTab = (next: typeof tab) => {
    setTab(next);
    setFailure(undefined);
    setKey(undefined);
    mutation.reset();
  };
  const selectRow = (next: string) => {
    setFailure(undefined);
    setKey(next);
    mutation.reset();
  };
  const canResume = !report.readonly && !complete && !active;
  const canRead = report.owned || !!report.published_id;
  return <Stack gap="sm" className={styles.body}>
    <Group justify="space-between" gap="xs">
      <div className={styles.title}>
        <Text fw={650} size="sm">{report.title} · {report.version}</Text>
        <Text c="dimmed" size="sm" role="status">{checkStatus(report)}</Text>
        {!!report.visual_pages?.length && <details>
          <summary className={styles.summary}>Проверено только по изображению · {report.visual_pages.length} стр.</summary>
          <Text size="xs" c="dimmed">Без текстового слоя · с. {report.visual_pages.join(", ")}</Text>
        </details>}
      </div>
      <Group gap="xs">
        {!report.readonly && active && <Button variant="default" size="xs" disabled={busy || report.status === "paused"}
          onClick={() => mutation.mutate("pause")}>{report.status === "paused" ? "Завершаем страницу" : "Приостановить"}</Button>}
        {report.draft_id && <Button size="xs" variant="light" disabled={busy}
          onClick={() => open({ type: "draft", id: report.draft_id!, point: row?.decision?.item?.id ?? row?.id })}>Открыть черновик</Button>}
      </Group>
    </Group>
    {active && <><Progress value={100 * report.done / report.pages} size="sm" />
      <Text size="xs" c="dimmed">Можно закрыть окно. Результаты сохранятся, сверка продолжится в фоне.</Text></>}
    {report.readonly && <Alert>{report.published_id ? "Редакция опубликована. Отчёт доступен для просмотра."
      : !report.owned ? "Сверку ведёт другой эксперт. Его черновик и оригинал доступны только ему."
      : "Редакция сменилась. Этот отчёт доступен только для чтения."}</Alert>}
    {(rejected.length > 0 || canResume) && <Alert color="orange" title={report.problem
      ? problems[report.problem] ?? "Сверка приостановлена" : rejected.length ? "Не все страницы обработаны" : "Сверка приостановлена"}>
      <Stack gap="xs">
        {rejected.length > 0 && <details>
          <summary className={styles.summary}>Без результата · {rejected.length} стр.</summary>
          <div className={styles.failures}>
            {rejected.map(([n, code]) => <button key={n} type="button" disabled={!canRead || busy}
              onClick={() => { setLoaded(undefined); setFailure(Number(n)); }}>С. {n} · {problems[code] ?? "Нет результата"}</button>)}
          </div>
        </details>}
        {canResume && (config?.route && config.revision ? <>
          <Checkbox checked={consent === config.revision} disabled={busy}
            onChange={event => setConsent(event.currentTarget.checked ? config.revision! : "")}
            label={"Разрешаю досверить публичный документ без данных пациентов. Осталось страниц — " +
              (report.pages - report.done) + (config.route === "local" ? ". Локальная модель. " : ". Платные запросы через OpenRouter. ") + scanConsent} />
          <Group><Button size="xs" disabled={consent !== config.revision || busy}
            onClick={() => mutation.mutate("resume")}>Продолжить сверку</Button></Group>
        </> : <Text size="sm">Модель недоступна. Проверьте настройки подключения.</Text>)}
      </Stack>
    </Alert>}
    {canRead && <>
      <Group justify="space-between" gap="xs">
        <Group gap={5}>
          <Button size="xs" variant={tab === "pending" && !failure ? "light" : "default"} disabled={busy}
            onClick={() => changeTab("pending")}>На рассмотрении · {report.pending}</Button>
          <Button size="xs" variant={decided && !failure ? "light" : "default"} disabled={busy}
            onClick={() => changeTab("decided")}>Разобрано · {report.findings.length - report.pending - notes.length}</Button>
          {notes.length > 0 && <Button size="xs" variant={tab === "notes" && !failure ? "light" : "default"}
            disabled={busy} onClick={() => changeTab("notes")}>Для сведения · {notes.length}</Button>}
        </Group>
        {row && !failure && choices.length > 1 && <Select
          aria-label="Перейти к замечанию" size="xs" searchable allowDeselect={false}
          style={{ flex: "1 1 14rem", minWidth: 0, maxWidth: "23rem" }}
          placeholder="Страница, пункт или тип" nothingFoundMessage="Нет совпадений"
          value={row.key} disabled={busy}
          data={choices.map((item, i) => ({
            value: item.key,
            label: (i + 1) + ". С. " + item.page + " · " + (item.id ? item.id + " · " : "") +
              findingLabel(item),
          }))}
          onChange={value => { if (value) selectRow(value); }}
        />}
        {row && !failure && <Group gap={6} wrap="nowrap">
          <ActionIcon aria-label="Предыдущее замечание" variant="default" disabled={!index || busy}
            onClick={() => selectRow(choices[index - 1].key)}><IconChevronLeft size={17} /></ActionIcon>
          <Text size="sm">{index + 1} из {choices.length}</Text>
          <ActionIcon aria-label="Следующее замечание" variant="default" disabled={index === choices.length - 1 || busy}
            onClick={() => selectRow(choices[index + 1].key)}><IconChevronRight size={17} /></ActionIcon>
        </Group>}
      </Group>
      {page && end ? <div className={styles.layout}>
        <OriginalPages key={failure ? "error-" + failure : "original-" + row.key} report={report} start={page} end={end}
          locations={failure ? undefined : locations.data} pointId={failure ? undefined : pointId}
          sectionPage={failure ? undefined : row.candidate?.section_page ?? row.section_page}
          grade={failure ? undefined : row.visual_grade ?? row.split_evidence?.[0]?.visual_grade}
          loaded={n => {
            if (!failure) setLoaded(current => ({
              key: row.key, pages: current?.key === row.key ? [...current.pages, n] : [n],
            }));
          }} />
        {failure ? <Stack gap="sm">
          <Text fw={600}>Страница {failure} не обработана</Text>
          <Text size="sm">{problems[report.failures[String(failure)]] || "Нет результата сверки."}</Text>
          {!report.readonly && <Button variant="default" disabled={busy}
            onClick={() => editDraft()}>Исправить в редакторе</Button>}
          <Button variant="light" disabled={busy} onClick={() => setFailure(undefined)}>К замечаниям</Button>
        </Stack> : <Review key={row.key} row={row} report={report} busy={busy}
          follow={item => { changeTab(item.decision ? "decided" : "pending"); selectRow(item.key); }}
          ready={loaded?.key === row.key && Array.from({ length: (row.end_page ?? page) - page + 1 },
            (_, i) => page + i).every(n => loaded.pages.includes(n))}
          decide={mutation.mutate} edit={editDraft} />}
      </div> : <Paper p="md" withBorder>
        <Text fw={600}>{decided ? "Пока нет решений" : complete
          ? report.findings.length ? "Все замечания разобраны" : "Модель не нашла расхождений"
          : "На обработанных страницах нет открытых замечаний"}</Text>
        {!decided && <Text c="dimmed" size="sm" mt={4}>{complete
          ? "Модель может пропускать ошибки. Итоговую проверку и публикацию выполняет эксперт."
          : "Новые замечания появятся здесь по мере обработки."}</Text>}
      </Paper>}
    </>}
    {mutation.error && <Alert color="red">{mutation.error.message}</Alert>}
    <Group justify="flex-end"><Button variant="default" disabled={busy} onClick={onClose}>Закрыть отчёт</Button></Group>
  </Stack>;
}

export function GuidelineCheckDialog(props: Props) {
  const { id, onClose } = props;
  const mobile = useIsMobile();
  const report = useQuery({
    queryKey: [...checksKey, id],
    queryFn: () => http.get<Report>(checkUrl(id)),
    refetchInterval: query => query.state.data && isChecking(query.state.data) ? 2500 : false,
    retry: false,
  });
  return <Modal opened size="min(1180px, 96vw)" fullScreen={mobile} onClose={onClose} title="Сверка с оригиналом">
    {report.error ? <Alert color="red">{report.error.message} <Button size="xs" onClick={() => report.refetch()}>Повторить</Button></Alert>
      : report.data ? <ReportBody {...props} report={report.data} /> : <Loader />}
  </Modal>;
}
