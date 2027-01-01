import {
  Alert,
  Button,
  Checkbox,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconBook2, IconSearch } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { PageNavigation } from "../../components/PageNavigation";
import { plural } from "../../lib/format";
import { useUser } from "../access/session";
import { useGuidelines, type Guideline } from "./board";
import { ImportGuidelines, type GuidelineWorkspaceRequest } from "./ImportGuidelines";
import { GuidelineHistoryDialog } from "./GuidelineHistory";
import { checkStatus, useGuidelineChecks, type CheckSummary } from "./guidelineChecks";
import { guidelineResults } from "./guidelineResults";
import { GuidelineReader, Passage, reference, type PassageActions } from "./GuidelinePassages";
import styles from "./Workspace.module.css";

export { Attached, Passage, reference } from "./GuidelinePassages";

type BrowserProps = PassageActions & {
  items: Guideline[];
  selected?: string[];
  onSelect?: (ids: string[]) => void;
  max?: number;
};

const initialFilters = { search: "", edition: null as string | null, archive: false, review: false };

export function Library({ items, selected = [], onSelect, max = 100, onEdit, onHistory, onProof }: BrowserProps) {
  const [params, setParams] = useSearchParams();
  const list = useRef<HTMLDivElement>(null);
  const [filters, setFilters] = useState(initialFilters);
  const { search, edition, archive, review } = filters;
  const [offset, setOffset] = useState(1);
  const expert = Boolean(onEdit && !onSelect);
  const checks = useGuidelineChecks(expert);
  const byEdition = useMemo(() => {
    const result = new Map<string, CheckSummary>();
    if (expert) {
      for (const check of checks.data?.checks ?? []) {
        if (check.edition_id && !result.has(check.edition_id)) result.set(check.edition_id, check);
      }
    }
    return result;
  }, [expert, checks.data]);
  const reviewing = expert && review;
  const point = params.get("point");
  const exactEdition = !onSelect ? params.get("edition") : null;
  const focus = !onSelect && point ? items.find((item) =>
    item.id === point && (!exactEdition || item.edition_id === exactEdition)) : undefined;
  const archived = archive || Boolean(focus && !focus.is_current);
  const documents = useMemo(
    () =>
      Array.from(
        new Map(
          items.filter((i) => i.is_current).map((g) => [g.guideline_id, g]),
        ).values(),
      ),
    [items],
  );
  const { count, page, pages, focusedIndex, visible, active, activeDocument, emptyQueues, editionRow, pending } =
    guidelineResults({ items, byEdition, edition, exactEdition, archived, reviewing, search, focus, offset, size: onSelect ? 5 : 10 });
  const showPoint = useCallback((id?: string) => {
    const next = new URLSearchParams();
    if (exactEdition) next.set("edition", exactEdition);
    if (id) next.set("point", id);
    setParams(next, { replace: true });
  }, [exactEdition, setParams]);
  useEffect(() => {
    if (!reviewing || !checks.data || checks.isError || checks.isFetching) return;
    // После решения не возвращаем врача к прежнему пункту при следующем обновлении.
    if (focus && focusedIndex < 0) showPoint();
    if (offset !== page) setOffset(page);
  }, [reviewing, checks.data, checks.isError, checks.isFetching, focus, focusedIndex, offset, page, showPoint]);
  useEffect(() => {
    if (!focus) return;
    if (!exactEdition && !focus.is_current && !archive) setFilters(prev => ({ ...prev, archive: true }));
    if (focusedIndex < 0 && !reviewing) {
      setFilters(prev => ({ ...prev, search: "", edition: null }));
      setOffset(1);
    }
    const target = list.current?.querySelector<HTMLElement>('[aria-pressed="true"]');
    const panel = list.current;
    if (panel && target) {
      const bounds = panel.getBoundingClientRect();
      const row = target.getBoundingClientRect();
      if (row.top < bounds.top) panel.scrollTop -= bounds.top - row.top;
      else if (row.bottom > bounds.bottom) panel.scrollTop += row.bottom - bounds.bottom;
    }
  }, [focus?.id, focusedIndex, exactEdition, reviewing, archive]);
  useEffect(() => {
    if (list.current && !focus) list.current.scrollTop = 0;
  }, [page, active?.id]);
  useEffect(() => {
    if (exactEdition) {
      setFilters(initialFilters);
      setOffset(1);
    }
  }, [exactEdition]);
  const changeFilters = (patch: Partial<typeof filters>) => {
    setFilters(prev => ({ ...prev, ...patch }));
    setOffset(1);
    if (!onSelect && point) showPoint();
  };
  function status(doc: Guideline) {
    const check = byEdition.get(doc.edition_id);
    return (
      <Text size="xs" fw={550} c={check?.pending ? "orange" : check?.status === "completed" ? "teal" : "dimmed"}>
        {checks.isError ? "Статус сверки недоступен" : checks.data ? checkStatus(check) : "Загрузка статуса сверки…"}
      </Text>
    );
  }
  function documentCheck(doc: Guideline) {
    return (
      <div className={styles.documentCheck} key={doc.edition_id}>
        <div>
          <Text size="xs" fw={600}>{doc.guideline_id} · {doc.version}{!doc.is_current && " · Архив"}</Text>
          {status(doc)}
        </div>
        {checks.isError ? (
          <Button size="xs" variant="default" onClick={() => void checks.refetch()}>Повторить</Button>
        ) : (
          <Button size="xs" variant="light" disabled={!checks.data || (!doc.is_current && !byEdition.has(doc.edition_id))}
            onClick={() => onProof?.(doc.edition_id)}>
            {byEdition.has(doc.edition_id) ? "Открыть сверку" : "Проверить документ"}
          </Button>
        )}
      </div>
    );
  }
  const filter = (
    <Stack gap="xs">
      {exactEdition && (
        <Alert color={editionRow ? "blue" : "orange"}>
          <Group justify="space-between" gap="xs">
            <Text size="sm">{editionRow ? "Публикация из истории · " + editionRow.version : "Запрошенная публикация недоступна."}</Text>
            <Button size="xs" variant="subtle" onClick={() => {
              setFilters(initialFilters);
              setOffset(1);
              setParams({}, { replace: true });
            }}>
              Ко всем рекомендациям
            </Button>
          </Group>
        </Alert>
      )}
      <Group gap="xs">
        <TextInput
          aria-label="Поиск по рекомендациям"
          placeholder="Текст, раздел или номер пункта"
          style={{ flex: "2 1 240px" }}
          leftSection={<IconSearch size={16} />}
          value={search}
          onChange={e => changeFilters({ search: e.currentTarget.value })}
        />
        {!exactEdition && <Select
          aria-label="Рекомендация"
          clearable
          placeholder="Все рекомендации"
          style={{ flex: "1 1 195px" }}
          data={documents.map((doc) => ({ value: doc.guideline_id, label: doc.guideline_id }))}
          renderOption={({ option }) => {
            const doc = documents.find((g) => g.guideline_id === option.value);
            return doc && (
              <Stack gap={2} className={styles.page}>
                <Text size="sm" fw={550}>{doc.title}</Text>
                <Text size="xs" c="dimmed">{option.label} · {doc.version}</Text>
                {expert && status(doc)}
              </Stack>
            );
          }}
          value={edition}
          onChange={edition => changeFilters({ edition })}
        />}
      </Group>
      <Group justify="space-between" gap="xs">
        <Text size="sm" c="dimmed">
          {plural(count, "пункт", "пункта", "пунктов")}{" "}
          {onSelect && "· Выбрано " + selected.length + " из " + max}
        </Text>
        {expert && (
          <Checkbox
            label="На рассмотрении"
            checked={reviewing}
            disabled={!checks.data && !reviewing}
            onChange={e => changeFilters({ review: e.currentTarget.checked })}
          />
        )}
        {!onSelect && !exactEdition && (
          <Checkbox
            label="Включая архив"
            checked={archived}
            onChange={e => changeFilters({ archive: e.currentTarget.checked })}
          />
        )}
        {(search || edition || reviewing) && (
          <Button
            size="xs"
            variant="subtle"
            onClick={() => changeFilters({ search: "", edition: null, review: false })}
          >
            Сбросить
          </Button>
        )}
      </Group>
      {expert && activeDocument && documentCheck(activeDocument)}
      {!count && (
        <Text size="sm" c="dimmed">
          {!items.length ? "Рекомендации ещё не загружены." : reviewing && !search
            ? "Нет пунктов на рассмотрении."
            : "Нет совпадений. Измените условия поиска."}
        </Text>
      )}
      {emptyQueues.map(documentCheck)}
    </Stack>
  );
  const pager = pages > 1 && (
    <PageNavigation
      value={page}
      total={pages}
      onChange={(v) => {
        setOffset(v);
        if (!onSelect) showPoint();
        else requestAnimationFrame(() => list.current?.scrollIntoView({ block: "start" }));
      }}
    />
  );
  if (onSelect)
    return (
      <Stack gap="xs" className={styles.page}>
        {filter}
        <div className={styles.choices} ref={list} key={page}>
          {visible.map((g) => (
            <Paper key={g.id} withBorder className={styles.choiceItem}>
              <label className={styles.choice}>
                <input type="checkbox" checked={selected.includes(g.id)}
                  disabled={selected.length >= max && !selected.includes(g.id)}
                  onKeyDown={event => {
                    if (event.key === "Enter") { event.preventDefault(); event.currentTarget.click(); }
                  }}
                  onChange={event => onSelect(event.currentTarget.checked
                    ? [...selected, g.id] : selected.filter(k => k !== g.id))} />
                <span>
                  <span className={styles.choiceRef}>{reference(g)}</span>
                  <span className={styles.choiceText}>{g.title} · {g.section_no} {g.section}</span>
                </span>
              </label>
              <details className={styles.choiceDetails}>
                <summary>Текст пункта {g.item_id}</summary>
                <Passage item={g} />
              </details>
            </Paper>
          ))}
        </div>
        {pager}
      </Stack>
    );
  return (
    <Stack className={styles.page}>
      {filter}
      {point && !focus && <Alert color="orange">Запрошенный пункт недоступен. Выберите другой из списка.</Alert>}
      {active && <div className={styles.guideSplit} data-expert={expert}>
        <div className={styles.guideNav}>
          <div className={styles.guideList} ref={list} tabIndex={-1}>
            {visible.map((g) => (
              <UnstyledButton
                key={g.id}
                className={styles.item}
                data-active={active?.id === g.id}
                aria-pressed={active?.id === g.id}
                onClick={() => {
                  if (g.id !== point) showPoint(g.id);
                }}
              >
                <Text size="xs" c="dimmed">
                  {!g.is_current && "Архив · "}
                  {reference(g)}
                  {pending(g) > 0 && (
                    <Text span size="xs" c="orange" fw={600}> · На рассмотрении: {pending(g)}</Text>
                  )}
                </Text>
                <Text size="sm" fw={600} mt={4}>
                  {g.title}
                </Text>
                <Text size="sm" mt={2}>
                  {g.section_no} {g.section}
                </Text>
              </UnstyledButton>
            ))}
          </div>
          {pager && <div className={styles.guidePages}>{pager}</div>}
        </div>
        <GuidelineReader active={active} items={items} pending={pending(active)} exactEdition={exactEdition}
          onHistory={onHistory} onEdit={onEdit} onProof={onProof}
          follow={() => setFilters(prev => ({ ...prev, review: false }))} back={() => {
            const target = list.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]') ?? list.current;
            target?.focus({ preventScroll: true });
            target?.scrollIntoView({ block: "center" });
          }} />
      </div>}
    </Stack>
  );
}

export function GuidelinesPage() {
  const lib = useGuidelines();
  const expert = useUser().role === "expert";
  const [, setParams] = useSearchParams();
  const [history, setHistory] = useState<Guideline | null>(null);
  const [workspace, openWorkspace] = useState<GuidelineWorkspaceRequest | null>(null);
  return (
    <Stack className={styles.page}>
      <Group justify="space-between">
        <Group gap="sm" wrap="nowrap" miw={0}>
          <IconBook2 size={25} color="var(--accent)" style={{ flex: "none" }} />
          <Title order={1} size="h2">
            Клинические рекомендации
          </Title>
        </Group>
        {expert && <ImportGuidelines request={workspace} open={openWorkspace} />}
      </Group>
      {lib.error ? (
        <Alert color="red">
          {lib.error.message}{" "}
          <Button size="xs" onClick={() => lib.refetch()}>
            Повторить
          </Button>
        </Alert>
      ) : !lib.data ? (
        <Loader />
      ) : (
        <Library
          items={lib.data}
          onHistory={setHistory}
          onProof={expert ? (id, point) => openWorkspace({ type: "proof", id, point }) : undefined}
          onEdit={expert ? (item) => openWorkspace({ type: "edit", id: item.edition_id, point: item.item_id }) : undefined}
        />
      )}
      {history && (
        <GuidelineHistoryDialog
          code={history.guideline_id}
          title={history.title}
          close={() => setHistory(null)}
          openEdition={(entry) => {
            setHistory(null);
            setParams({ edition: entry.edition_id }, { replace: true });
          }}
          restoreEdition={expert ? (entry) => {
            setHistory(null);
            openWorkspace({ type: "restore", id: entry.edition_id });
          } : undefined}
        />
      )}
    </Stack>
  );
}
