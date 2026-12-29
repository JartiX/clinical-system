import {
  ActionIcon, Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper,
  Progress, Select, SimpleGrid, Stack, Text, TextInput,
} from "@mantine/core";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, checkStatus, checkUrl, isChecking, useGuidelineChecks, type Finding, type Report } from "./guidelineChecks";
import { draftsKey, itemFields } from "./guidelineDocuments";
import { OriginalPages } from "./OriginalPages";
import { Difference } from "./GuidelineFields";
import type { GuidelineWorkspaceRequest } from "./ImportGuidelines";
import styles from "./GuidelineCheckDialog.module.css";

type Props = { id: string; point?: string; open: (request: GuidelineWorkspaceRequest) => void; onClose: () => void };
type Decision = { action: "apply" | "reject" | "undo" | "reviewed"; details?: {
  section_no: string; section: string; uur: string; udd: number;
} };
const kinds = { edit: "Исправление", addition: "Новый пункт", page: "Ручная сверка", unmatched: "Пункт не сопоставлен" };
const actions = { apply: "Принято", reject: "Отклонено", reviewed: "Проверено вручную" };
const problems: Record<string, string> = {
  too_large: "Слишком много текста для одного запроса",
  no_layer: "Нет текстового слоя для проверки перед отправкой",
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

function Review({ row, report, busy, ready, decide, edit }: {
  row: Finding; report: Report; busy: boolean; ready: boolean; decide: (change: Decision) => void; edit: () => void;
}) {
  const proposal = row.candidate;
  const [number, setNumber] = useState(proposal?.section_no ?? "");
  const [section, setSection] = useState(proposal?.section ?? "");
  const [uur, setUur] = useState(proposal?.uur ?? "");
  const [udd, setUdd] = useState(proposal?.udd?.toString() ?? "");
  const valid = !proposal || (number.trim() && section.trim() && uur && udd);
  const editable = !report.readonly && !row.decision;
  const manual = row.kind === "unmatched" || row.kind === "page";
  return <Stack gap="sm" className={styles.review}>
    <Group gap="xs">
      <Badge color={manual ? "orange" : "teal"} variant="light">{kinds[row.kind]}</Badge>
      <Text fw={600} size="sm">{row.id && row.id + " · "}с. {row.page}{row.end_page && "–" + row.end_page}</Text>
    </Group>
    {row.field && <Difference label={itemFields[row.field]} before={row.before} after={row.after}
      previousLabel="В разметке" nextLabel="Предложение модели" />}
    {proposal && <>
      <Paper withBorder p="sm">
        <Text size="sm">{proposal.text}</Text>
        {proposal.comment && <Text mt="sm" size="sm" c="dimmed">{proposal.comment}</Text>}
      </Paper>
      {proposal.incomplete_comment && <Alert color="orange">
        Модель не подтвердила комментарий целиком. В предложение вошёл только текст пункта. Сверьте и дополните комментарий в черновике.
      </Alert>}
      {editable && <>
        <Text size="sm">Сверьте текст, раздел и уровни с оригиналом. Номер пункта присвоится автоматически.</Text>
        {!!report.sections.length && <Select label="Раздел из документа" searchable placeholder="Выбрать или заполнить ниже"
          data={report.sections.map((entry, i) => ({ value: String(i), label: entry.section_no + " · " + entry.section }))}
          value={report.sections.findIndex(item => item.section_no === number && item.section === section).toString()}
          onChange={value => {
            if (value === null) return;
            const entry = report.sections[Number(value)];
            setNumber(entry.section_no);
            setSection(entry.section);
          }} allowDeselect={false} nothingFoundMessage="Укажите раздел вручную" />}
        <div className={styles.section}>
          <TextInput label="Номер" value={number} maxLength={48} onChange={e => setNumber(e.currentTarget.value)} />
          <TextInput label="Заголовок раздела" value={section} maxLength={1024} onChange={e => setSection(e.currentTarget.value)} />
        </div>
        <SimpleGrid cols={2} spacing="xs">
          <Select label="УУР" data={["A", "B", "C"]} value={uur || null} onChange={value => setUur(value ?? "")} />
          <Select label="УДД" data={["1", "2", "3", "4", "5"]} value={udd || null} onChange={value => setUdd(value ?? "")} />
        </SimpleGrid>
      </>}
    </>}
    {manual && <>
      <Text size="sm">{row.kind === "unmatched"
        ? "Модель не смогла сопоставить этот пункт с оригиналом. Проверьте текст и номер страницы."
        : row.discarded ? "Не удалось подтвердить точный текст предложения. Проверьте границы пункта и продолжение на соседней странице."
        : "Модель отметила неясный фрагмент. Проверьте, все ли пункты и их продолжения попали в разметку."}</Text>
      {editable && <Button variant="default" disabled={busy} onClick={edit}>Исправить в редакторе</Button>}
    </>}
    {row.decision && <Group gap="xs">
      <Text size="sm" fw={600}>{actions[row.decision.action]}{row.decision.item && " · " + row.decision.item.id} · {row.decision.actor}</Text>
      {!report.readonly && <Button variant="default" size="xs" disabled={busy} onClick={() => decide({ action: "undo" })}>Отменить решение</Button>}
    </Group>}
    {editable && (manual
      ? <Button disabled={!ready || busy} onClick={() => decide({ action: "reviewed" })}>Проверено вручную</Button>
      : <>
        <Group gap="xs">
          <Button disabled={!ready || !valid || busy} onClick={() => decide({
            action: "apply", details: proposal ? { section_no: number, section, uur, udd: Number(udd) } : undefined,
          })}>{proposal ? "Добавить в черновик" : "Внести в черновик"}</Button>
          <Button variant="default" disabled={!ready || busy} onClick={() => decide({ action: "reject" })}>Отклонить</Button>
        </Group>
        <Text size="xs" c="dimmed">Публикация выполняется отдельно. Решение можно отменить во вкладке «Разобрано».</Text>
      </>)}
  </Stack>;
}


function ReportBody({ id, point, open, onClose, report }: Props & { report: Report }) {
  const client = useQueryClient();
  const config = useGuidelineChecks(true).data;
  const [consent, setConsent] = useState("");
  const [decided, setDecided] = useState(false);
  const [key, setKey] = useState<string | undefined>(() => point
    ? report.findings.find(f => !f.decision && f.id === point)?.key : undefined);
  const [failure, setFailure] = useState<number>();
  const [loaded, setLoaded] = useState<{ key: string; pages: number[] }>();
  const choices = report.findings.filter(row => Boolean(row.decision) === decided);
  const row = choices.find(item => item.key === key) ?? choices[0];
  useEffect(() => {
    if (row && row.key !== key) setKey(row.key);
  }, [row?.key, key]);
  const index = choices.indexOf(row);
  const page = failure ?? row?.page;
  const end = failure ?? row?.end_page ?? (row?.kind === "page" || row?.kind === "unmatched"
    ? Math.min(row.page + 1, report.pages) : page);
  const complete = report.status === "completed";
  const active = isChecking(report);
  const refresh = () => {
    void client.invalidateQueries({ queryKey: checksKey });
    void client.invalidateQueries({ queryKey: draftsKey });
  };
  const mutation = useMutation({
    mutationFn: async (change: Decision | "pause" | "resume" | "draft") => {
      if (change === "draft") {
        const draft = await http.post<{ id: string }>(checkUrl(id) + "/draft", {});
        open({ type: "draft", id: draft.id, point: failure ? undefined : row?.id, page });
        return;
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
        setDecided(false);
        setKey(row.key);
      } else {
        setKey(choices[index + 1]?.key ?? choices[0]?.key);
      }
    },
    onSettled: refresh,
  });
  const busy = mutation.isPending;
  const rejected = Object.entries(report.failures);
  const changeTab = (next: boolean) => {
    setDecided(next);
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
              onClick={() => setFailure(Number(n))}>С. {n} · {problems[code] ?? "Нет результата"}</button>)}
          </div>
        </details>}
        {canResume && (config?.route && config.revision ? <>
          <Checkbox checked={consent === config.revision} disabled={busy}
            onChange={event => setConsent(event.currentTarget.checked ? config.revision! : "")}
            label={"Разрешаю досверить публичный документ без данных пациентов. Осталось страниц — " +
              (report.pages - report.done) + (config.route === "local" ? ". Локальная модель." : ". Платные запросы через OpenRouter.")} />
          <Group><Button size="xs" disabled={consent !== config.revision || busy}
            onClick={() => mutation.mutate("resume")}>Продолжить сверку</Button></Group>
        </> : <Text size="sm">Модель недоступна. Проверьте настройки подключения.</Text>)}
      </Stack>
    </Alert>}
    {canRead && <>
      <Group justify="space-between" gap="xs">
        <Group gap={5}>
          <Button size="xs" variant={!decided && !failure ? "light" : "default"} disabled={busy}
            onClick={() => changeTab(false)}>На рассмотрении · {report.pending}</Button>
          <Button size="xs" variant={decided && !failure ? "light" : "default"} disabled={busy}
            onClick={() => changeTab(true)}>Разобрано · {report.findings.length - report.pending}</Button>
        </Group>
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
          loaded={n => {
            if (!failure) setLoaded(current => ({
              key: row.key, pages: current?.key === row.key ? [...current.pages, n] : [n],
            }));
          }} />
        {failure ? <Stack gap="sm">
          <Text fw={600}>Страница {failure} не обработана</Text>
          <Text size="sm">{problems[report.failures[String(failure)]] || "Нет результата сверки."}</Text>
          {!report.readonly && <Button variant="default" disabled={busy}
            onClick={() => mutation.mutate("draft")}>Исправить в редакторе</Button>}
          <Button variant="light" onClick={() => setFailure(undefined)}>К замечаниям</Button>
        </Stack> : <Review key={row.key} row={row} report={report} busy={busy}
          ready={loaded?.key === row.key && loaded.pages.includes(page) && loaded.pages.includes(row.end_page ?? page)}
          decide={mutation.mutate} edit={() => mutation.mutate("draft")} />}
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
