import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  MultiSelect,
  Group,
  Loader,
  Modal,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  Tabs,
  Text,
  TextInput,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconChevronRight, IconSearch, IconTextScan2 } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { PageNavigation } from "../../components/PageNavigation";
import { nameKey, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useUpload } from "../upload/UploadContext";
import {
  colors,
  periodLabel,
  runSummary,
  factDate,
  methods,
  statuses,
  summary,
  types,
  useFacts,
  needsComparison,
  type Fact,
  type Overview,
} from "./facts";
import { Review, Flags } from "./Review";
import { ReviewTools } from "./ReviewTools";
import { ContextLinks } from "./ContextLinks";
import { Comparisons } from "./Comparisons";
import { useDrafts } from "./facts";
import { useUser } from "../access/session";
import { Assistance } from "../assistant/Assistance";
import styles from "./FactsPage.module.css";

export function FactsPage() {
  const { code = "" } = useParams();
  return <Workspace key={code} code={code} />;
}

function Workspace({ code }: { code: string }) {
  const { overview, extract, review } = useFacts(code);
  const mobile = useIsMobile();
  const upload = useUpload();
  const [model, setModel] = useState(false);
  const [selection, setSelection] = useState<string[]>([]);
  const [params, setParams] = useSearchParams();
  const selected = params.get("fact");
  const setSelected = (id?: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set("fact", id);
    else next.delete("fact");
    setParams(next, { replace: true });
  };
  const drafts = useDrafts(code);
  const active = params.get("comparison");
  const canAssist = useUser().role !== "admin";
  const view = params.get("view");
  const assisting = !active && view === "assistance" && canAssist;
  const setTab = (next: string | null) => setParams(next && next !== "facts" ? { view: next } : {}, { replace: true });
  const [queue, setQueue] = useState<string[]>([]);
  const [savedFact, setSavedFact] = useState<string>();
  const data = overview.data;
  if (overview.isLoading) return <Loader />;
  if (overview.error || !data) return <Alert color="red">{overview.error?.message ?? "Нет данных"}</Alert>;
  const { facts, documents, pending, failed, last_run, conflicts, courses, comparisons = [] } = data;
  const tab = assisting ? "assistance" : !facts.length ? "facts" : active ? "comparisons"
    : view && ["courses", "conflicts", "comparisons"].includes(view) ? view : "facts";
  const byId = new Map(facts.map((f) => [f.id, f]));
  const fact = selected ? byId.get(selected) : undefined;
  const busy = extract.isPending || data.queued;
  const plan = data.model_plan ?? [];
  const selectedDocs = plan.filter((item) => selection.includes(item.id));
  const parts = selectedDocs.reduce((count, item) => count + item.parts, 0);
  const withModel = model && data.model_available;
  const incomplete = plan.filter((item) => item.failed);
  const changedCatalog = last_run?.report.failed_documents?.some((item) => item.reason === "catalog_changed");
  const blocked = last_run?.report.failed_documents?.some((item) => item.reason === "privacy");
  const route = data.model_route === "local" ? "Локальный маршрут" : "Шлюз для синтетики";
  const unverified = (ids: string[]) => ids.some((id) => byId.get(id)?.status === "unconfirmed");
  const show = (id: string, ids: string[]) => {
    setSavedFact(undefined);
    setQueue(ids);
    setSelected(id);
    review.reset();
  };
  const links = (ids: string[]) =>
    ids.map((id) => {
      const item = byId.get(id);
      return (
        item && (
          <Anchor key={id} disabled={busy} component="button" ta="left" size="sm" onClick={() => show(id, ids)}>
            {item.label} · {factDate(item)}
            {item.dose && " · " + item.dose} · {statuses[item.status]}
          </Anchor>
        )
      );
    });
  const visibleQueue = queue.filter((id) => byId.has(id));
  const position = fact ? visibleQueue.indexOf(fact.id) : -1;
  return (
    <Stack gap="sm" className={styles.workspace}>
      <Stack gap={2}>
        <Title order={3}>{assisting ? "Помощник по карте" : "Проверка фактов"}</Title>
        <Text size="sm" c="dimmed">
          {plural(documents, "текстовый документ", "текстовых документа", "текстовых документов")}
          {pending > 0 && " · Ждут обработки: " + pending}
          {!busy && failed > 0 && " · Ошибок: " + failed}
          {assisting && " · " + plural(facts.length, "факт из текста", "факта из текста", "фактов из текста")}
        </Text>
      </Stack>
      {selected && !fact && !review.isPending && !overview.isFetching && (
        <Alert color="orange" withCloseButton onClose={() => setSelected()}>
          Эта версия факта больше не доступна. Выберите актуальную запись в списке.
        </Alert>
      )}
      {busy && (
        <Group role="status" gap="xs">
          <Loader size="sm" />
          <Text size="sm">{data.model_progress
            ? "Идёт разбор моделью. Обработано частей — " + data.model_progress.processed + " из " + data.model_progress.total + "."
            : "Идёт обработка документов."} Можно закрыть страницу, работа продолжится в фоне.</Text>
        </Group>
      )}
      <Tabs value={tab} onChange={setTab}>
        <Tabs.List className={styles.views} mb="sm">
          {[
            ["facts", "Факты", facts.length],
            ...(facts.length ? [
              ["courses", "Курсы", courses.length],
              ["conflicts", "Расхождения", conflicts.length],
              ["comparisons", "Повторы", comparisons.filter(needsComparison).length],
            ] : []),
            ...(canAssist ? [["assistance", "Помощник", data.assistant_pending]] : []),
          ].map(([value, label, count]) => (
            <Tabs.Tab key={value} value={String(value)} px={{ base: 6, sm: "md" }} fz={{ base: "xs", sm: "sm" }}>
              {label}
              {(!!count || value === "comparisons") && " · " + count}
            </Tabs.Tab>
          ))}
        </Tabs.List>
        <Tabs.Panel value="facts">
          {documents > 0 && <Stack gap="sm" mb="sm">
            <Group gap="sm">
              {data.model_available && (
                <Checkbox
                  label="Использовать модель"
                  checked={model}
                  disabled={busy}
                  onChange={(e) => { setModel(e.currentTarget.checked); setSelection(plan.map((item) => item.id)); }}
                />
              )}
              <Button
                variant={last_run ? "default" : "filled"}
                leftSection={<IconTextScan2 size={18} />}
                loading={extract.isPending}
                disabled={busy || (withModel && (!parts || selectedDocs.length !== selection.length))}
                onClick={() => extract.mutate({ use_model: withModel, document_ids: withModel ? selection : undefined })}
              >
                {last_run ? "Повторить извлечение" : "Извлечь факты"}
              </Button>
            </Group>
            {withModel && (
              <Paper withBorder p="sm">
                <Stack gap="xs">
                  <Group justify="space-between">
                    <Text fw={600} size="sm">{route} · Выбрано документов — {selectedDocs.length} из {plan.length}</Text>
                    <Group gap="sm">
                      <Anchor component="button" size="sm" disabled={busy} onClick={() => setSelection(plan.map((item) => item.id))}>Выбрать все</Anchor>
                      <Anchor component="button" size="sm" disabled={busy} onClick={() => setSelection([])}>Снять выбор</Anchor>
                    </Group>
                  </Group>
                  <MultiSelect label="Документы для модели" searchable clearable disabled={busy}
                    data={plan.map((item, index) => ({ value: item.id, label: (index + 1) + ". " + item.title + (item.date ? " · " + item.date : "") }))}
                    value={selection} onChange={setSelection} placeholder={selection.length ? undefined : "Выберите документы"}
                    styles={{ pill: { maxWidth: "100%", height: "auto" }, input: { overflowWrap: "anywhere" } }} />
                  <Text size="sm" c="dimmed">
                    Модель обработает все выбранные документы за один запуск. Частей текста — {parts}.
                    {data.model_route === "synthetic" && " Текст будет отправлен через OpenRouter. Запросы оплачиваются по тарифу модели."}
                  </Text>
                </Stack>
              </Paper>
            )}
            {!busy && !failed && last_run?.status === "done" && <Text size="xs" c="dimmed">
              Последнее извлечение · {runSummary(last_run.status, last_run.report)}
            </Text>}
            {!busy && !!last_run?.report.masked_parts && <Text size="sm" c="dimmed">
              Строки с возможными личными данными скрыты от модели. Проверьте их в исходных документах.
            </Text>}
            {data.model_available && <ContextLinks code={code} plan={plan} route={route} busy={busy} />}
            {extract.error && <Alert color="red">{extract.error.message}</Alert>}
            {!busy && last_run &&
            (last_run.status !== "done" || failed > 0) && (
              <Group gap="xs">
                <Text size="sm" role="status" c={last_run.status === "done" ? "dimmed" : "orange"}>
                  {runSummary(last_run.status, last_run.report)}
                </Text>
                {!!incomplete.length && (
                  <Text size="sm">
                    Незавершённых документов — {incomplete.length}. Сохранённая позиция первого — {incomplete[0].processed} из {incomplete[0].total} символов.
                    {blocked
                      ? " Передача остановлена. Проверьте обезличивание, в том числе имена и контакты в соседних фразах."
                      : changedCatalog
                      ? " Словарь изменился. Выберите нужные документы и запустите извлечение с моделью заново."
                      : " Продолжение отправит оставшиеся части с перекрытием."} {route}.
                  </Text>
                )}
                {data.model_failed > 0 && data.model_available && !changedCatalog && !blocked && (
                  <Button size="xs" variant="light" onClick={() => extract.mutate({ use_model: true, retry_only: true, document_ids: incomplete.map((item) => item.id) })}>
                    Продолжить разбор моделью
                  </Button>
                )}
              </Group>
            )}
          </Stack>}
          {!facts.length ? (
            busy ? null : (
              <Paper withBorder p="xl">
                <Stack align="center" gap="xs" ta="center">
                  <Title order={4}>
                    {!documents ? "Нет текстовых документов" : failed ? "Извлечение не завершено" : last_run ? "Факты не найдены" : "Факты ещё не извлечены"}
                  </Title>
                  <Text size="sm" c="dimmed" maw={480}>
                    {!documents
                      ? "Загрузите текст осмотра, выписки или беседы."
                      : "После извлечения здесь можно сверить каждый факт с цитатой из документа и сохранить решение врача."}
                  </Text>
                  {!documents && <Button onClick={() => upload.open(code)}>Загрузить файлы</Button>}
                </Stack>
              </Paper>
            )
          ) : (
            <Queue code={code} drafts={drafts} facts={facts} show={show} disabled={busy} />
          )}
        </Tabs.Panel>
        <Tabs.Panel value="assistance">
          {assisting && canAssist && <Assistance code={code} overview={data} busy={busy} show={show} />}
        </Tabs.Panel>
        <Tabs.Panel value="comparisons">
          {active && !comparisons.some((g) => g.id === active) && !overview.isFetching && (
            <Alert mb="sm" color="orange" withCloseButton onClose={() => setTab("comparisons")}>
              Состав записей изменился. Проверьте актуальные группы.
            </Alert>
          )}
          {tab === "comparisons" && (
            <Comparisons
              code={code}
              groups={comparisons}
              byId={byId}
              show={show}
              model={data.model_available}
              busy={busy}
              active={active}
              select={(id) => setParams(id ? { comparison: id } : { view: "comparisons" }, { replace: true })}
            />
          )}
        </Tabs.Panel>
        <Tabs.Panel value="courses">
          <Stack gap="xs">
            {!courses.length && <Text c="dimmed">Курсов препаратов пока нет.</Text>}
            {courses.map((course, i) => (
              <Paper withBorder p="sm" key={i}>
                <Stack gap={6}>
                  <Group gap="xs">
                    <Badge variant="light" color={course.basis === "actual" ? "teal" : "indigo"}>
                      {course.basis === "actual" ? "Фактический приём" : "Назначение"}
                    </Badge>
                    <Text fw={600}>{course.label}</Text>
                  </Group>
                  <Text size="sm">
                    {periodLabel(course, byId)}
                    {course.dates_estimated && " · Окончание рассчитано по длительности"}
                  </Text>
                  {unverified(course.fact_ids) && (
                    <Text size="sm" c="dimmed">
                      Есть непроверенные сведения
                    </Text>
                  )}
                  {course.fact_ids.some((id) =>
                    byId.get(id)?.comparisons?.some((group) => group.decision !== "separate")
                  ) && (
                    <Text size="sm" c="orange">
                      В источниках есть похожие записи. Повтор текста сам по себе не подтверждает непрерывный приём.
                    </Text>
                  )}
                  {course.periods.map((period, index) => (
                    <div className={styles.period} key={index}>
                      <Text size="sm" fw={600}>
                        {period.dose || "Доза неизвестна"}
                        {period.frequency && " · " + period.frequency}
                      </Text>
                      {(course.periods.length > 1 || period.start !== course.start || period.end !== course.end) && (
                        <Text size="sm">{periodLabel(period, byId)}</Text>
                      )}
                    </div>
                  ))}
                  {course.reason && <Text size="sm">Причина: {course.reason}</Text>}
                  {links(course.fact_ids)}
                </Stack>
              </Paper>
            ))}
          </Stack>
        </Tabs.Panel>
        <Tabs.Panel value="conflicts">
          <Stack gap="xs">
            {!conflicts.length && <Text c="dimmed">Расхождений для сверки не найдено.</Text>}
            {conflicts.map((conflict, i) => (
              <Paper withBorder p="sm" key={i}>
                <Stack gap={6}>
                  <Text fw={600}>{conflict.message}</Text>
                  {links(conflict.fact_ids)}
                </Stack>
              </Paper>
            ))}
          </Stack>
        </Tabs.Panel>
      </Tabs>
      <Modal
        opened={!!fact}
        transitionProps={{ duration: 0 }}
        onClose={() => !review.isPending && setSelected(undefined)}
        fullScreen={mobile}
        size="lg"
        title={fact?.status === "unconfirmed" ? "Проверка факта" : "Карточка факта"}
        closeButtonProps={{ "aria-label": "Закрыть" }}
      >
        {fact && (
          <Stack gap="sm">
            {visibleQueue.length > 1 && (
              <Group justify="space-between" gap={4}>
                <Button
                  size="xs"
                  variant="default"
                  disabled={review.isPending || position < 1}
                  onClick={() => show(visibleQueue[position - 1], visibleQueue)}
                >
                  Назад
                </Button>
                <Text size="sm">
                  {position + 1} из {visibleQueue.length}
                </Text>
                <Button
                  size="xs"
                  variant="default"
                  disabled={review.isPending || position + 1 >= visibleQueue.length}
                  onClick={() => show(visibleQueue[position + 1], visibleQueue)}
                >
                  Далее
                </Button>
              </Group>
            )}
            {savedFact === fact.id && <Text c="teal" size="sm" role="status">Решение по факту сохранено</Text>}
            <Review
              key={fact.id + ":" + fact.version}
              fact={fact}
              code={code}
              review={review}
              draft={drafts.data[fact.id]}
              saveDraft={(item) => {
                drafts.update(item ? [item] : [], [fact.id]);
                if (item) setSelected();
              }}
              saved={(id) => {
                drafts.update([], [fact.id]);
                setSavedFact(id);
                setQueue(queue.map((item) => (item === fact.id ? id : item)));
                setSelected(id);
              }}
            />
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}

const initial = { q: "", status: "", type: "", method: "" };
const pageSize = 20;
function Queue({
  code,
  drafts,
  facts,
  show,
  disabled,
}: {
  code: string;
  drafts: ReturnType<typeof useDrafts>;
  facts: Overview["facts"];
  show: (id: string, ids: string[]) => void;
  disabled: boolean;
}) {
  const [filters, setFilters] = useState(initial);
  const [page, setPage] = useState(1);
  const list = useRef<HTMLDivElement>(null);
  const change = (patch: Partial<typeof filters>) => {
    setPage(1);
    setFilters({ ...filters, ...patch });
  };
  const q = nameKey(filters.q);
  const rows = facts.filter(
    (f: Fact) =>
      (!filters.status ||
        (filters.status === "novel" ? !!f.term_candidate && !f.code && f.status !== "rejected" : filters.status === "range"
          ? f.status !== "rejected" && ["above", "below"].includes(f.reference_status ?? "")
          : filters.status === "draft"
            ? drafts.data[f.id]
            : filters.status === "context"
              ? f.status === "unconfirmed" && f.review_reason
              : filters.status === f.status)) &&
      (!filters.type || filters.type === f.fact_type) &&
      (!filters.method || filters.method === f.source_method) &&
      (!q ||
        nameKey(
          [f.label, f.code, summary(f), f.reason, f.reviewer, ...f.sources.flatMap((s) => [s.title, s.quote])].join(
            " ",
          ),
        ).includes(q)),
  );
  const counts = new Map<string, number>();
  for (const f of facts) {
    if (["above", "below"].includes(f.reference_status ?? "") && f.status !== "rejected")
      counts.set("range", (counts.get("range") ?? 0) + 1);
    if (f.term_candidate && !f.code && f.status !== "rejected") counts.set("novel", (counts.get("novel") ?? 0) + 1);
    if (drafts.data[f.id]) counts.set("draft", (counts.get("draft") ?? 0) + 1);
    counts.set(f.status, (counts.get(f.status) ?? 0) + 1);
    if (f.review_reason && f.status === "unconfirmed") counts.set("context", (counts.get("context") ?? 0) + 1);
  }
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.max(1, Math.min(page, pages));
  const visible = rows.slice((current - 1) * pageSize, current * pageSize);
  return (
    <Stack gap="sm">
      {(counts.size > 1 || filters.status) && (
        <Group gap={6}>
          <Button size="xs" variant={!filters.status ? "filled" : "default"} onClick={() => change({ status: "" })}>
            Все · {facts.length}
          </Button>
          {Object.entries({ ...statuses, context: "Сверить контекст", novel: "Вне словаря", range: "Вне интервала", draft: "Черновики" })
            .filter(([s]) => counts.has(s) || s === filters.status)
            .map(([status, title]) => (
              <Button
                size="xs"
                key={status}
                variant={filters.status === status ? "filled" : "default"}
                onClick={() => change({ status })}
              >
                {title} · {counts.get(status) ?? 0}
              </Button>
            ))}
        </Group>
      )}
      <SimpleGrid cols={{ base: 2, sm: 3 }} spacing="xs" className={styles.filters}>
        <TextInput
          leftSection={<IconSearch size={16} />}
          placeholder="Поиск факта"
          aria-label="Поиск факта"
          value={filters.q}
          onChange={(e) => change({ q: e.currentTarget.value })}
        />
        <Select
          placeholder="Все типы"
          aria-label="Тип факта"
          clearable
          value={filters.type || null}
          data={Array.from(new Set(facts.map((f) => f.fact_type)), (value) => ({
            value,
            label: types[value] ?? value,
          }))}
          onChange={(value) => change({ type: value ?? "" })}
        />
        <Select
          placeholder="Все методы"
          aria-label="Способ извлечения"
          clearable
          value={filters.method || null}
          data={Object.entries(methods).map(([value, label]) => ({ value, label }))}
          onChange={(value) => change({ method: value ?? "" })}
        />
      </SimpleGrid>
      <ReviewTools
        code={code}
        facts={facts}
        visible={visible}
        drafts={drafts}
        disabled={disabled}
        showDrafts={() => change({ ...initial, status: "draft" })}
      />
      {Object.values(filters).some(Boolean) && (
        <Group justify="space-between">
          <Text size="sm">Найдено: {rows.length}</Text>
          <Anchor component="button" size="sm" onClick={() => change(initial)}>
            Сбросить фильтры
          </Anchor>
        </Group>
      )}
      {!rows.length && (
        <Text c="dimmed" ta="center" py="xl">
          По этим условиям фактов не найдено
        </Text>
      )}
      {!!rows.length && (
        <Paper withBorder ref={list} style={{ scrollMarginTop: 72 }}>
          <div className={styles.labels} aria-hidden>
            <span>Факт</span><span>Цитата из источника</span><span>Статус</span>
          </div>
          {visible.map((f) => (
            <UnstyledButton
              key={f.id}
              className={styles.row}
              disabled={disabled}
              onClick={() =>
                show(
                  f.id,
                  rows.map((item) => item.id),
                )
              }
            >
              <span className={styles.info}>
                <Text size="xs" c="dimmed" component="span">
                  {factDate(f)} · {types[f.fact_type] ?? f.fact_type}
                </Text>
                <Text fw={600} component="span">
                  {f.label}
                </Text>
                {summary(f) && (
                  <Text size="sm" component="span">
                    {summary(f)}
                  </Text>
                )}
                <Flags fact={f} />
                {drafts.data[f.id] && (
                  <Text component="span" size="xs" c="blue" fw={600}>
                    Есть черновик
                  </Text>
                )}
              </span>
              <span className={styles.quote}>
                {f.sources.slice(0, 2).map((src, i) => (
                  <Text component="span" display="block" size="sm" key={i}>
                    «{src.quote}»
                  </Text>
                ))}
                {!f.sources.length && "Без цитаты"}
                {f.sources.length > 2 && (
                  <Text size="xs" c="dimmed" component="span" display="block">
                    Ещё {plural(f.sources.length - 2, "цитата", "цитаты", "цитат")}
                  </Text>
                )}
              </span>
              <Badge className={styles.status} color={colors[f.status]} variant="light" tt="none" size="md">
                {statuses[f.status]}
              </Badge>
              <IconChevronRight size={16} />
            </UnstyledButton>
          ))}
        </Paper>
      )}
      {pages > 1 && (
        <PageNavigation
          total={pages}
          value={current}
          onChange={(next) => {
            setPage(next);
            list.current?.scrollIntoView({ block: "start" });
          }}
        />
      )}
    </Stack>
  );
}
