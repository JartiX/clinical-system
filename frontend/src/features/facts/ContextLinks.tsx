import { Alert, Anchor, Badge, Button, Group, Loader, Mark, Modal, Paper, Select, Stack, Text, Title } from "@mantine/core";
import { IconLink } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, enc, http } from "../../api/client";
import { formatDate, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import { useSingleAction } from "../../lib/useSingleAction";
import { actionLabel, colors, factDate, isHypothesisEvidence, statuses, type Fact, type Overview } from "./facts";
import styles from "./ContextLinks.module.css";

const kinds = {
  reference: "Возможная отсылка",
  discrepancy: "Возможное расхождение",
  change: "Изменение во времени",
  subject: "Проверить, о ком речь",
  plan_actual: "Назначение и фактический приём",
};

const notices: Partial<Record<Result["status"], string>> = {
  none: "Поиск связей ещё не выполнялся.",
  stale: "Документы изменились после поиска связей. Запустите разбор с моделью для актуальных источников.",
  failed: "Не удалось подобрать связи. Повторите разбор с моделью.",
};

const decisions = {
  pending: { label: "На проверке", color: "orange" },
  confirmed: { label: "Принята", color: "teal" },
  rejected: { label: "Отклонена", color: "gray" },
};

type Kind = keyof typeof kinds;
type Decision = "confirmed" | "rejected" | null;
type Source = {
  doc_id: string;
  fragment_id: string;
  start: number;
  end: number;
  before: string;
  quote: string;
  after: string;
  title?: string;
  date?: string | null;
  fact_ids: string[];
};
type Chain = {
  uncertain?: boolean;
  id: string;
  kind: Kind;
  explanation: string;
  sources: Source[];
  decision: Decision;
  revision: string;
  needs_review: boolean;
};
type Result = {
  links: Chain[];
  status: "none" | "ready" | "partial" | "failed" | "empty" | "stale";
  documents: number;
  discarded: number;
  failed_batches?: number;
  skipped_fragments?: boolean;
  coverage: { eligible: number; processed: number } | null;
};
type Focus = { factId?: string };

const queryKey = (code: string) => ["patient", code, "context-links"];
const endpoint = (code: string) => "/api/patients/" + enc(code) + "/context-links";
const chainFactIds = (chain: Chain) => [...new Set(chain.sources.flatMap(source => source.fact_ids))];

export const useContextLinks = (code: string, enabled: boolean) => useQuery({
  queryKey: queryKey(code),
  queryFn: () => http.get<Result>(endpoint(code)),
  enabled,
});

export function contextLinkCounts(data?: Result) {
  const counts = new Map<string, number>();
  for (const chain of data?.links ?? []) {
    for (const id of chainFactIds(chain)) counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  return counts;
}

export function ContextLinksButton({ count, open }: { count?: number; open: () => void }) {
  return (
    <Button size="xs" variant="light" leftSection={<IconLink size={16} aria-hidden />}
      aria-haspopup="dialog" onClick={open}>
      Связи в документах{count !== undefined && " · " + count}
    </Button>
  );
}

type Props = {
  code: string;
  plan: Overview["model_plan"];
  facts: Fact[];
  modelAvailable: boolean;
  busy: boolean;
  focus: Focus | undefined;
  reviewing: boolean;
  close: () => void;
  show: (id: string, ids: string[]) => void;
  result: ReturnType<typeof useContextLinks>;
};

export function ContextLinks({ code, plan, facts, modelAvailable, busy, focus, reviewing, close, show, result }: Props) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [filter, setFilter] = useState("all");
  const save = useMutation({
    mutationFn: ({ chain, decision }: { chain: Chain; decision: Decision }) =>
      http.post<{ ok: true }>(endpoint(code) + "/" + enc(chain.id) + "/decision", { decision, revision: chain.revision }),
    onSettled: async () => {
      await client.invalidateQueries({ queryKey: queryKey(code) });
    },
  });
  const decide = useSingleAction(save, code);
  const data = result.data;
  const byFactId = new Map(facts.map(fact => [fact.id, fact]));
  const byDocId = new Map(plan.map(item => [item.id, item]));
  const fact = focus?.factId ? byFactId.get(focus.factId) : undefined;
  const links = (data?.links ?? []).filter(chain => !focus?.factId || chainFactIds(chain).includes(focus.factId));
  const options = [
    { value: "all", label: "Все виды" },
    ...Object.entries(kinds).filter(([kind]) => links.some(row => row.kind === kind)).map(([value, label]) => ({ value, label })),
  ];
  const selectedKind = options.some(option => option.value === filter) ? filter : "all";
  const visible = selectedKind === "all" ? links : links.filter(row => row.kind === selectedKind);
  const closeDialog = () => {
    if (save.isPending) return;
    save.reset();
    setFilter("all");
    close();
  };
  const error = save.error instanceof ApiError && save.error.status === 409
    ? "Связь или источники изменились. Сверьте актуальные цитаты и примите решение заново."
    : save.error?.message;
  const blocked = busy || save.isPending || result.isFetching || result.isError || data?.status === "stale";
  if (!focus) return null;
  return (
    <Modal opened={!reviewing} fullScreen={mobile} size="xl" title={focus.factId ? "Связи факта" : "Связи в документах"}
      closeButtonProps={{ "aria-label": "Закрыть", disabled: save.isPending }} onClose={closeDialog}>
      <Stack gap="sm" className={styles.content}>
        {fact && <Title order={4}>{fact.label} · {factDate(fact)}</Title>}
        {busy && <Text size="sm" c="dimmed" role="status">Идёт обработка документов. Список обновится после её завершения.</Text>}
        {!data && result.isFetching && (
          <Group gap="xs" role="status"><Loader size="xs" /><Text size="sm">Загружаем связи…</Text></Group>
        )}
        {result.isError && !result.isFetching && (
          <Alert color="orange" title="Не удалось обновить связи">
            <Button size="xs" variant="default" onClick={() => void result.refetch()}>Повторить загрузку</Button>
          </Alert>
        )}
        {data && (
          <>
            <ResultSummary data={data} modelAvailable={modelAvailable} />
            {focus.factId && !links.length && <Text size="sm">Для текущей версии факта нет связанных цепочек.</Text>}
            {links.length > 0 && (
              <>
                <Text size="sm">Сверьте предложенные моделью связи по цитатам перед принятием решения.</Text>
                {options.length > 2 && <Select label="Вид связи" data={options} value={selectedKind} allowDeselect={false}
                  onChange={value => setFilter(value ?? "all")} maw={360} />}
                <Stack component="ul" gap="md" className={styles.items}>
                  {visible.map(chain => {
                    const related = chainFactIds(chain).flatMap(id => byFactId.get(id) ?? []);
                    const ids = related.map(fact => fact.id);
                    const evidence = related.filter(isHypothesisEvidence).map(fact => fact.id);
                    const state = chain.needs_review
                      ? { label: "Нужна повторная сверка", color: "orange" }
                      : decisions[chain.decision ?? "pending"];
                    return (
                      <Paper component="li" withBorder p={{ base: "sm", sm: "md" }} key={chain.id}>
                        <Stack gap="sm">
                          <Group justify="space-between" gap={6}>
                            <Title order={4}>{kinds[chain.kind] ?? "Связь по источникам"}</Title>
                            <Badge variant="light" color={state.color}>{state.label}</Badge>
                          </Group>
                          {chain.uncertain && !chain.decision && (
                            <Text size="sm" c="orange">При повторной сверке остались сомнения. Сопоставьте звенья по цитатам.</Text>
                          )}
                          {chain.explanation && <Text size="sm" className={styles.explanation}>{chain.explanation}</Text>}
                          <Stack component="ol" gap={0} className={styles.sources}>
                            {chain.sources.map(source => {
                              const doc = byDocId.get(source.doc_id);
                              return <LinkSource key={source.doc_id + ":" + source.fragment_id + ":" + source.start + ":" + source.end}
                                code={code} source={source} title={doc?.title ?? source.title ?? "Документ"}
                                date={doc ? doc.date : source.date}
                                facts={source.fact_ids.flatMap(id => byFactId.get(id) ?? [])}
                                disabled={busy || save.isPending} show={id => show(id, ids)} />;
                            })}
                          </Stack>
                          {error && save.variables?.chain.id === chain.id && <Alert color="orange">{error}</Alert>}
                          <Group gap="xs" className={styles.actions} aria-busy={save.isPending && save.variables?.chain.id === chain.id}>
                            {chain.decision ? (
                              <Button size="sm" variant="default" disabled={blocked}
                                onClick={() => decide({ chain, decision: null })}>Пересмотреть связь</Button>
                            ) : (
                              <>
                                <Button size="sm" variant="light" disabled={blocked}
                                  onClick={() => decide({ chain, decision: "confirmed" })}>Принять связь</Button>
                                <Button size="sm" variant="default" disabled={blocked}
                                  onClick={() => decide({ chain, decision: "rejected" })}>Отклонить связь</Button>
                              </>
                            )}
                            {chain.decision === "confirmed" && evidence.length > 0 && (
                              <Button size="sm" variant="default" component={Link}
                                to={"/patients/" + enc(code) + "/hypotheses"}
                                state={{ contextFactIds: evidence }}
                                disabled={blocked}
                                onClick={event => { if (blocked) event.preventDefault(); }}>
                                К новой гипотезе · {evidence.length}
                              </Button>
                            )}
                          </Group>
                          {save.isPending && save.variables?.chain.id === chain.id && (
                            <Text size="xs" c="dimmed" role="status">Сохраняем решение…</Text>
                          )}
                          {chain.decision === "confirmed" && evidence.length === 0 && (
                            <Text size="sm" c="dimmed">Для гипотезы сначала проверьте связанные факты.</Text>
                          )}
                        </Stack>
                      </Paper>
                    );
                  })}
                </Stack>
              </>
            )}
          </>
        )}
        {error && !visible.some(chain => chain.id === save.variables?.chain.id) && <Alert color="orange">{error}</Alert>}
      </Stack>
    </Modal>
  );
}

function ResultSummary({ data, modelAvailable }: { data: Result; modelAvailable: boolean }) {
  const notice = notices[data.status];
  return (
    <>
      {notice && <Alert color={data.status === "none" ? "blue" : "orange"}>
        {notice}
        {data.status === "none" && (modelAvailable
          ? " Связи ищутся при извлечении фактов с моделью по выбранным документам."
          : " Для этой карты сейчас недоступно извлечение с моделью.")}
      </Alert>}
      {data.status === "partial" && !!data.failed_batches &&
        <Alert color="orange">Часть запросов завершилась с ошибкой. Показаны сохранённые результаты.</Alert>}
      {data.status === "partial" && !data.failed_batches &&
        <Alert color="orange">Результаты неполные. Ниже связи, доступные для сверки.</Alert>}
      {data.documents > 0 && (
        <Text size="sm" c="dimmed">
          Последний разбор · {plural(data.documents, "документ", "документа", "документов")}.
          {data.coverage && " Прочитано доступных фрагментов — " + data.coverage.processed + " из " + data.coverage.eligible + "."}
          {data.skipped_fragments && " Фрагменты, не прошедшие проверку перед отправкой, исключены."}
        </Text>
      )}
      {data.discarded > 0 && <Text size="sm" c="dimmed">Отклонено при проверке ответов и цитат — {data.discarded}.</Text>}
      {!data.links.length && (data.status === "empty" || data.status === "partial") && (
        <Text size="sm">Связей с проверяемыми цитатами не найдено.</Text>
      )}
    </>
  );
}

function LinkSource({ code, source, title, date, facts, disabled, show }: {
  code: string; source: Source; title: string; date?: string | null; facts: Fact[];
  disabled: boolean; show: (id: string) => void;
}) {
  const url = `/patients/${enc(code)}/documents/${enc(source.doc_id)}?start=${source.start}&end=${source.end}`;
  return (
    <li className={styles.source}>
      <Stack gap={6} miw={0}>
        <Text size="sm" fw={550}>
          <Anchor inherit component={Link} to={url}>{title}</Anchor>
          {date && <Text span size="xs" fw={400} c="dimmed"> · {formatDate(date)}</Text>}
        </Text>
        <Text component="blockquote" size="sm" className={styles.quote}>
          {source.before}<Mark>{source.quote}</Mark>{source.after}
        </Text>
        {facts.length ? facts.map(fact => (
          <Group key={fact.id} gap={6} align="baseline">
            <Anchor size="sm" component="button" ta="left" disabled={disabled} onClick={() => show(fact.id)}>
              {[fact.label, actionLabel(fact), factDate(fact)].filter(Boolean).join(" · ")}
            </Anchor>
            <Badge variant="light" size="sm" color={fact.review_reason ? "orange" : colors[fact.status]}>
              {fact.review_reason ? "Сверить контекст" : statuses[fact.status]}
            </Badge>
          </Group>
        )) : <Text size="xs" c="dimmed">Нет связанного факта в карте</Text>}
      </Stack>
    </li>
  );
}
