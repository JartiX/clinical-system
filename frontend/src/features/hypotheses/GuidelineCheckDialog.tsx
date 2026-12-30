import {
  ActionIcon, Alert, Badge, Button, Checkbox, Group, Loader, Modal, Paper,
  Progress, Select, SimpleGrid, Stack, Text, TextInput,
} from "@mantine/core";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { checksKey, checkStatus, checkUrl, isChecking, scanConsent, useGuidelineChecks, type Finding, type Report, type SplitRange } from "./guidelineChecks";
import { draftsKey, evidenceLabel, evidenceOptions, evidenceValue, itemFields, type EvidenceLevel } from "./guidelineDocuments";
import { OriginalPages } from "./OriginalPages";
import { splitSectionContext } from "./board";
import { Difference } from "./GuidelineFields";
import type { GuidelineWorkspaceRequest } from "./ImportGuidelines";
import styles from "./GuidelineCheckDialog.module.css";

type Props = { id: string; point?: string; open: (request: GuidelineWorkspaceRequest) => void; onClose: () => void };
type Decision = { action: "apply" | "reject" | "undo" | "reviewed"; details?: {
  section_no: string; section: string; uur: string; udd: EvidenceLevel;
} };
const kinds = { edit: "Исправление", addition: "Новый пункт", split: "Разделение пункта", page: "Ручная сверка", unmatched: "Пункт не сопоставлен" };
type OpenDraft = (point?: string, split?: SplitRange) => void;
const actions = { apply: "Принято", reject: "Отклонено", reviewed: "Проверено вручную" };
const observations = {
  included: "Фрагмент учтён в предложенной правке. Решение принимается в карточке этой правки.",
  covered: "Фрагмент уже присутствует в разметке. При повторной сверке пропуск не обнаружен.",
  outside: "Справочный текст без самостоятельной рекомендации и собственных уровней доказательности.",
  source: "Особенность печатного оригинала. Сохраняем исходную запись, пока нет уточнения издателя.",
  heading: "После комментария начинается другой раздел. Его текст сохранён отдельно при отображении.",
};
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

const instructions = {
  boundary: "Сверьте конец предыдущего пункта и начало следующего. Проверьте, где заканчивается комментарий и нет ли пропуска на стыке страниц.",
  unreadable: "Увеличьте скан и сравните плохо читаемый фрагмент с текстом и комментарием пункта.",
  missing: "Найдите все начала пунктов в PDF и сравните со списком ниже. Проверьте, не пропущен ли пункт или его продолжение.",
  source: "Сверьте выделенное место с PDF. Отличите ошибку распознавания от ошибки в самом оригинале.",
  metadata: "Сравните номер и заголовок раздела, УУР и УДД каждого пункта с подписями в PDF.",
  mismatch: "Сравните формулировку в PDF с текстом и комментарием пункта. Проверьте числа, ссылки и знаки препинания.",
};

function highlighted(text: string, quote: string) {
  const start = quote ? text.indexOf(quote) : -1;
  return start < 0 ? text : <>{text.slice(0, start)}<mark>{quote}</mark>{text.slice(start + quote.length)}</>;
}

function ManualReview({ row, report, busy, edit }: {
  row: Finding; report: Report; busy: boolean; edit?: OpenDraft;
}) {
  const passages = report.draft_passages?.map(p => ({
    ...p, end_page: report.passages?.find(original => original.id === p.id)?.end_page,
  })) ?? report.passages ?? [];
  const end = row.end_page ?? row.page;
  const previous = passages.filter(item => item.page < row.page).pop();
  const onPage = passages.filter(item =>
    item.page <= end && (item.end_page ?? item.page) >= row.page);
  const ids = new Set(onPage.map(item => item.id));
  if (row.observation?.point) ids.add(row.observation.point);
  if (row.id) ids.add(row.id);
  const suggestions = row.review_suggestions ?? [];
  for (const suggestion of suggestions) if (suggestion.id) ids.add(suggestion.id);
  if (previous && previous.page === row.page - 1 && !previous.end_page) ids.add(previous.id);
  const parents = new Set(onPage.map(item => item.continues));
  const context = passages.filter(item => ids.has(item.id) || parents.has(item.id)
    || (item.continues && ids.has(item.continues)));
  const quote = row.quote?.trim() ?? "";
  const matches = quote ? context.filter(item => item.text.includes(quote) || item.comment.includes(quote)
    || item.section.includes(quote)) : [];
  const target = matches.find(item => item.id === row.id) ?? matches.find(item => onPage.includes(item))
    ?? matches[0] ?? context.find(item => item.id === (row.id ?? row.observation?.point))
    ?? context.find(item => suggestions.some(suggestion => suggestion.id === item.id))
    ?? (row.reason === "source" ? onPage.find(item => item.page === row.page) ?? onPage[0] : undefined);
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const box = list.current;
    const active = box?.querySelector("details[open]");
    if (!box || !active) return;
    const mark = active.querySelector("mark");
    const top = (mark ?? active).getBoundingClientRect().top - box.getBoundingClientRect().top;
    box.scrollTop += top - (mark ? box.clientHeight / 2 : 0);
  }, [target?.id, quote]);
  const hint = row.observation ? observations[row.observation.reason] : row.reason ? instructions[row.reason] : row.kind === "unmatched"
    ? "Найдите выделенный пункт в PDF. Сверьте страницу, текст и комментарий, включая продолжение на соседней странице."
    : row.discarded ? instructions.boundary : "Сравните пункты в PDF с разметкой ниже. Проверьте начало и конец каждого пункта, комментарии и переходы между страницами.";
  return <>
    <Text size="sm">{hint}</Text>
    {row.reason === "source" && !row.observation && <Text size="sm" c="dimmed">
      Если ошибка напечатана в оригинале, сохраните исходный текст. Не восстанавливайте пропущенные значения по догадке.
    </Text>}
    {target && edit && <Button variant="light" disabled={busy} onClick={() => edit(target.id)}>
      Исправить {target.id} в черновике
    </Button>}
    {quote && <div className={styles.quote}>
      <Text size="xs" fw={600}>Ориентир в оригинале
        {matches.length > 0 && " · " + matches.map(item => item.id + (item.comment.includes(quote) ? " · комментарий" : "")).join(", ")}
      </Text>
      <Text size="sm">{quote}</Text>
    </div>}
    {suggestions.length > 0 && <details open={!row.observation} className={styles.suggestions}>
      <summary className={styles.summary}>Варианты модели · {suggestions.length}</summary>
      <Stack gap="xs" mt="xs">
        <Text size="sm">Не удалось однозначно определить место правки. Сравните варианты с PDF и при необходимости исправьте текст вручную.</Text>
        {suggestions.map((suggestion, index) => <Difference key={index}
          label={(suggestion.id ? suggestion.id + " · " : "") + (itemFields[suggestion.field as keyof typeof itemFields] ?? suggestion.field)}
          before={suggestion.before} after={suggestion.after} previousLabel="Исходный вариант" nextLabel="Вариант модели" />)}
      </Stack>
    </details>}
    <div>
      <Text size="sm" fw={600}>{report.draft_passages ? "Текущий черновик" : "Разметка на момент сверки"} · с. {row.page}{end > row.page && "–" + end}</Text>
      {!onPage.length && !row.observation && <Text size="sm" c="dimmed">{report.passages
        ? "На этой странице нет отдельных пунктов. Проверьте, продолжается ли предыдущий."
        : "В этом отчёте нет исходного текста разметки."}</Text>}
    </div>
    {!!context.length && <div className={styles.passages} ref={list}>
      {context.map(item => {
        const earlier = item.page < row.page;
        const parts = splitSectionContext(item.comment, report.section_boundaries?.[item.id]);
        const location = onPage.includes(item)
          ? earlier ? "Продолжение со стр. " + item.page
            : item.end_page && item.end_page > item.page ? "Стр. " + item.page + "–" + item.end_page : "Стр. " + item.page
          : earlier && item === previous && !item.end_page
            ? "Возможное продолжение со стр. " + item.page : "Связанный пункт · с. " + item.page;
        const words = (earlier && item.comment ? item.comment : item.text).trim().split(/\s+/);
        const anchor = (earlier ? words.slice(-9) : words.slice(0, 9)).join(" ");
        return <details key={item.id} open={item === target} className={styles.passage}>
          <summary>
            <strong>{item.id}</strong> · {location}
            {item.continues && " · Продолжает " + item.continues}
            <span className={styles.anchor}>{earlier ? "Конец" : "Начало"} · {anchor}</span>
          </summary>
          <Stack gap="xs" p="xs" pt={0}>
            <Text size="xs" c="dimmed">{item.section_no} · {highlighted(item.section, quote)} · УУР {item.uur} · {evidenceLabel(item.udd)}</Text>
            {edit && item.id !== target?.id && <Button variant="light" size="xs" disabled={busy} onClick={() => edit(item.id)}>
              Исправить {item.id} в черновике
            </Button>}
            <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(item.text, quote)}</Text>
            {item.comment && <div>
              <Text fw={600} size="xs">Комментарий</Text>
              <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(parts.comment, quote)}</Text>
              {parts.context && <>
                <Text fw={600} size="xs" mt="sm">Следующий раздел · {parts.boundary?.section_no}</Text>
                <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{highlighted(parts.context, quote)}</Text>
              </>}
            </div>}
          </Stack>
        </details>;
      })}
    </div>}
    {edit && <>
      <Text size="xs" c="dimmed">Закройте замечание только после сверки. Текст при этом не изменится.</Text>
      {!target && <Button variant="default" disabled={busy} onClick={() => edit(row.id ?? context[0]?.id)}>Исправить в редакторе</Button>}
    </>}
  </>;
}

function Review({ row, report, busy, ready, decide, edit, follow }: {
  follow: (item: Finding) => void;
  row: Finding; report: Report; busy: boolean; ready: boolean; decide: (change: Decision) => void; edit: OpenDraft;
}) {
  const proposal = row.candidate;
  const [number, setNumber] = useState(proposal?.section_no ?? "");
  const [section, setSection] = useState(proposal?.section ?? "");
  const [uur, setUur] = useState(proposal?.uur ?? "");
  const [udd, setUdd] = useState(proposal?.udd?.toString() ?? "");
  const valid = !proposal || (number.trim() && section.trim() && uur && udd);
  const editable = !report.readonly && !row.decision && !row.observation;
  const manual = row.kind === "unmatched" || row.kind === "page";
  const ranges = row.id ? report.embedded?.[row.id] : undefined;
  const original = report.passages?.find(item => item.id === row.id);
  const split = row.split;
  return <Stack gap="sm" className={styles.review}>
    <Group gap="xs">
      <Badge color={row.observation ? "blue" : manual ? "orange" : "teal"} variant="light">
        {row.observation ? "Для сведения" : kinds[row.kind]}
      </Badge>
      <Text fw={600} size="sm">{row.id && row.id + " · "}с. {row.page}{row.end_page && "–" + row.end_page}</Text>
    </Group>
    {row.visual && !row.observation && <Alert color="orange">Текст не удалось подтвердить автоматически. Сверьте его с изображением страницы.</Alert>}
    {split && <>
      <Text size="sm">В комментарий {row.id} попали самостоятельные рекомендации. У каждой свои уровни.
        Предлагаем оставить исходный номер и вынести следующие фрагменты в отдельные пункты.</Text>
      {row.modified && <Alert color="orange">Границы уже изменены в черновике. Проверьте его и отклоните прежний вариант, если он больше не нужен.</Alert>}
      <details className={styles.suggestions}>
        <summary className={styles.summary}>Что останется в {row.id}</summary>
        <Text size="sm" mt="xs">{original?.text}</Text>
        <Text size="sm" mt="xs" c="dimmed">{split.remaining || "Без комментария"}</Text>
      </details>
      <div className={styles.splitList}>
        {split.items.map((item, index) => <Paper key={index} withBorder p="sm">
          <Group gap={6}>
            <Text size="sm" fw={600}>{row.decision?.ids?.[index] ?? "Новый пункт " + (index + 1)}</Text>
            <Badge variant="light" tt="none">УУР {item.uur}</Badge>
            <Badge variant="light" color={item.udd === "not_stated" ? "orange" : "teal"} tt="none">
              {evidenceLabel(item.udd)}
            </Badge>
          </Group>
          <Text size="xs" c="dimmed" mt={4}>{item.section_no} · {item.section} · с. {item.page}</Text>
          <Text size="sm" mt="xs">{item.text}</Text>
          {item.comment && <Text size="sm" c="dimmed" mt="xs">{item.comment}</Text>}
          {editable && ranges?.[index] && <Button mt="xs" variant="subtle" size="compact-sm" disabled={busy}
            onClick={() => edit(row.id, ranges[index])}>Изменить границы</Button>}
        </Paper>)}
      </div>
      {split.items.some(item => item.udd === "not_stated") && <Alert color="orange">
        В оригинале отсутствует число УДД. Проверьте подпись в PDF. Значение не будет подставлено по соседним пунктам.
      </Alert>}
    </>}
    {row.field && <Difference label={itemFields[row.field]} before={row.before} after={row.after}
      previousLabel="В разметке" nextLabel={row.structure ? "По оригиналу" : "Предложение модели"} />}
    {proposal && <>
      <Paper withBorder p="sm">
        <Text size="sm">{proposal.text}</Text>
        {proposal.comment && <Text mt="sm" size="sm" c="dimmed">{proposal.comment}</Text>}
      </Paper>
      {proposal.unusual_grade && <Alert color="orange">Нестандартная подпись УДД. Проверьте значение по оригиналу.</Alert>}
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
          <Select label="УДД" data={evidenceOptions} value={udd || null} onChange={value => setUdd(value ?? "")} />
        </SimpleGrid>
      </>}
    </>}
    {row.observation && <>
      <Text size="sm" c="dimmed">Дополнительное подтверждение не требуется. Запись сохранена для сравнения с PDF.</Text>
      {report.findings.filter(item => row.observation?.related?.includes(item.key)).map(item =>
        <Button key={item.key} variant="light" disabled={busy} onClick={() => follow(item)}>
          {kinds[item.kind]} · {item.id} · с. {item.page}
        </Button>)}
      {!report.readonly && <Button variant="default" disabled={busy}
        onClick={() => edit(row.observation?.point ?? row.id)}>Открыть в редакторе</Button>}
    </>}
    {manual && <ManualReview row={row} report={report} busy={busy} edit={editable ? edit : undefined} />}
    {row.decision && <Group gap="xs">
      <Text size="sm" fw={600}>{actions[row.decision.action]}{row.decision.item && " · " + row.decision.item.id} · {row.decision.actor}</Text>
      {!report.readonly && <Button variant="default" size="xs" disabled={busy} onClick={() => decide({ action: "undo" })}>Отменить решение</Button>}
    </Group>}
    {editable && (manual
      ? <Button variant="default" disabled={!ready || busy} onClick={() => decide({ action: "reviewed" })}>
          {report.draft_passages ? "Сверено с черновиком" : "Оставить без изменений"}
        </Button>
      : <>
        <Group gap="xs">
          <Button disabled={!ready || !valid || busy || row.modified} onClick={() => decide({
            action: "apply", details: proposal ? { section_no: number, section, uur, udd: evidenceValue(udd) } : undefined,
          })}>{split ? "Разделить в черновике" : proposal ? "Добавить в черновик" : "Внести в черновик"}</Button>
          <Button variant="default" disabled={!ready || busy} onClick={() => decide({ action: "reject" })}>Отклонить</Button>
          {row.id && <Button variant="subtle" disabled={busy} onClick={() => edit(row.id)}>Открыть редактор</Button>}
        </Group>
        <Text size="xs" c="dimmed">Публикация выполняется отдельно. Решение можно отменить во вкладке «Разобрано».</Text>
      </>)}
  </Stack>;
}


function ReportBody({ id, point, open, onClose, report }: Props & { report: Report }) {
  const client = useQueryClient();
  const config = useGuidelineChecks(true).data;
  const [consent, setConsent] = useState("");
  const [tab, setTab] = useState<"pending" | "decided" | "notes">("pending");
  const decided = tab === "decided";
  const notes = report.findings.filter(row => row.observation);
  const [key, setKey] = useState<string | undefined>(() => point
    ? (report.findings.find(f => !f.decision && f.id === point && f.kind === "split")
      ?? report.findings.find(f => !f.decision && !f.observation && f.id === point))?.key : undefined);
  const [failure, setFailure] = useState<number>();
  const [loaded, setLoaded] = useState<{ key: string; pages: number[] }>();
  const choices = tab === "notes" ? notes : report.findings.filter(row => !row.observation && Boolean(row.decision) === decided);
  const row = choices.find(item => item.key === key) ?? choices[0];
  useEffect(() => {
    if (row && row.key !== key) setKey(row.key);
  }, [row?.key, key]);
  const index = choices.indexOf(row);
  const page = failure ?? row?.source_page ?? row?.page;
  const end = failure ?? row?.end_page ?? (row?.kind === "page" || row?.kind === "unmatched"
    ? Math.min(row.page + 1, report.pages) : page);
  const complete = report.status === "completed";
  const active = isChecking(report);
  const refresh = () => {
    void client.invalidateQueries({ queryKey: checksKey });
    void client.invalidateQueries({ queryKey: draftsKey });
  };
  const mutation = useMutation({
    mutationFn: async (change: Decision | "pause" | "resume" | { action: "draft"; point?: string; split?: SplitRange }) => {
      if (typeof change !== "string" && change.action === "draft") {
        const draft = await http.post<{ id: string }>(checkUrl(id) + "/draft", {});
        await client.invalidateQueries({ queryKey: checksKey });
        open({ type: "draft", id: draft.id, point: change.point, page, split: change.split });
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
        setTab("pending");
        setKey(row.key);
      } else {
        setKey(choices[index + 1]?.key ?? choices[0]?.key);
      }
    },
    onSettled: refresh,
  });
  const busy = mutation.isPending;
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
              onClick={() => setFailure(Number(n))}>С. {n} · {problems[code] ?? "Нет результата"}</button>)}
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
              (item.observation ? "Для сведения" : item.field ? itemFields[item.field] : kinds[item.kind]),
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
          sectionPage={failure ? undefined : row.candidate?.section_page ?? row.section_page}
          loaded={n => {
            if (!failure) setLoaded(current => ({
              key: row.key, pages: current?.key === row.key ? [...current.pages, n] : [n],
            }));
          }} />
        {failure ? <Stack gap="sm">
          <Text fw={600}>Страница {failure} не обработана</Text>
          <Text size="sm">{problems[report.failures[String(failure)]] || "Нет результата сверки."}</Text>
          {!report.readonly && <Button variant="default" disabled={busy}
            onClick={() => mutation.mutate({ action: "draft" })}>Исправить в редакторе</Button>}
          <Button variant="light" onClick={() => setFailure(undefined)}>К замечаниям</Button>
        </Stack> : <Review key={row.key} row={row} report={report} busy={busy}
          follow={item => { changeTab(item.decision ? "decided" : "pending"); selectRow(item.key); }}
          ready={loaded?.key === row.key && Array.from({ length: (row.end_page ?? page) - page + 1 },
            (_, i) => page + i).every(n => loaded.pages.includes(n))}
          decide={mutation.mutate} edit={(point, split) => mutation.mutate({ action: "draft", point, split })} />}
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
