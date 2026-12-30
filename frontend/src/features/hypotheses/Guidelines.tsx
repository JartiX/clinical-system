import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  Menu,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconArrowUp, IconBook2, IconDots, IconHistory, IconPencil, IconSearch } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { enc } from "../../api/client";
import { PageNavigation } from "../../components/PageNavigation";
import { plural } from "../../lib/format";
import { useIsCompact } from "../../lib/useIsMobile";
import { useUser } from "../access/session";
import { splitSectionContext, term, useGuidelines, useSectionBoundary, type Guideline } from "./board";
import { evidenceLabel } from "./guidelineDocuments";
import { ImportGuidelines, type GuidelineWorkspaceRequest } from "./ImportGuidelines";
import { ExportEdition, GuidelineHistoryDialog } from "./GuidelineHistory";
import { checkStatus, useGuidelineChecks, type CheckSummary } from "./guidelineChecks";
import styles from "./Workspace.module.css";

export const reference = (item: Guideline) => item.version + " · " + item.item_id + " · с. " + item.page;

export function Passage({ item }: { item: Guideline }) {
  const { comment, context, boundary } = splitSectionContext(item.comment, useSectionBoundary(item));
  return (
    <Stack gap="xs" className={styles.page}>
      <Group gap="xs">
        {!item.is_current && (
          <Badge color="orange" variant="light">
            Архив
          </Badge>
        )}
        <Text size="sm" c="dimmed">
          {reference(item)}
        </Text>
        <Badge variant="light" tt="none">
          УУР {item.uur}
        </Badge>
        <Badge variant="light" tt="none" color={item.udd === "not_stated" ? "orange" : "teal"}>
          {evidenceLabel(item.udd)}
        </Badge>
      </Group>
      <Text fw={640} size="lg">{item.title}</Text>
      <Text size="sm" fw={550}>
        {item.section_no} · {item.section}
      </Text>
      {item.source_section && (
        <details className={styles.source}>
          <summary>Заголовок после распознавания</summary>
          <Text size="sm" mt={4}>{item.source_section}</Text>
        </details>
      )}
      {item.continues && <Text size="sm">Продолжение пункта {item.continues}</Text>}
      <Text className={styles.document + " " + styles.body} size="md" lh={1.75}>
        {item.text}
      </Text>
      {comment && (
        <>
          <Text size="sm" fw={600}>
            Комментарий к рекомендации
          </Text>
          <Text size="sm" className={styles.body}>
            {comment}
          </Text>
        </>
      )}
      <Text size="xs" c="dimmed">
        Источник · {item.source_file} · с. {item.page}
      </Text>
      {boundary && context && (
        <Paper withBorder p="sm" radius="md" className={styles.page}>
          <Stack gap="xs">
            <Group gap="xs">
              <Badge variant="light" color="gray" tt="none">Следующий раздел · {boundary.section_no}</Badge>
              {boundary.page && <Text size="xs" c="dimmed">Начало по оглавлению · с. {boundary.page}</Text>}
            </Group>
            <Text size="sm" c="dimmed">Контекст из оригинала за пределами комментария к рекомендации</Text>
            <Text size="sm" className={styles.body}>{context}</Text>
          </Stack>
        </Paper>
      )}
    </Stack>
  );
}

export function Attached({ items, ids, remove }: { items: Guideline[]; ids: string[]; remove?: (id: string) => void }) {
  return (
    <Stack gap="xs">
      {ids.map((id) => {
        const row = items.find((g) => g.id === id);
        return (
          <Paper p="sm" withBorder key={id} className={styles.page}>
            {row ? (
              <details className={styles.detail}>
                <summary>
                  {!row.is_current && "Архив · "}
                  {reference(row)} · {row.title}
                </summary>
                <Passage item={row} />
              </details>
            ) : (
              <Text c="orange">Редакция недоступна · {id.split(":")[1]}</Text>
            )}
            {remove && (
              <Button variant="subtle" color="red" size="xs" mt={4} onClick={() => remove(id)}>
                Снять ссылку
              </Button>
            )}
          </Paper>
        );
      })}
    </Stack>
  );
}

type BrowserProps = {
  items: Guideline[];
  selected?: string[];
  onSelect?: (ids: string[]) => void;
  max?: number;
  onEdit?: (item: Guideline) => void;
  onProof?: (editionId: string, point?: string) => void;
  onHistory?: (item: Guideline) => void;
};
export function Library({ items, selected = [], onSelect, max = 100, onEdit, onHistory, onProof }: BrowserProps) {
  const compact = useIsCompact();
  const [params, setParams] = useSearchParams();
  const passage = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [edition, setEdition] = useState<string | null>(null);
  const [archive, setArchive] = useState(false);
  const [offset, setOffset] = useState(1);
  const [review, setReview] = useState(false);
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
  const pending = (g: Guideline) => byEdition.get(g.edition_id)?.points[g.item_id] ?? 0;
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
  const words = term(search).split(/\s+/).filter(Boolean);
  const scope = items.filter(
    (g) =>
      (exactEdition ? g.edition_id === exactEdition : archived || g.is_current) &&
      (!edition || Boolean(exactEdition) || g.guideline_id === edition),
  );
  const rows = scope.filter(
    (g) =>
      (!reviewing || pending(g) > 0) &&
      words.every((word) =>
        term(
          [g.title, g.version, g.guideline_id, g.section, g.source_section, g.section_no, g.item_id, g.text, g.comment].join(" "),
        ).includes(word),
      ),
  );
  const size = onSelect ? 5 : 10;
  const pages = Math.ceil(rows.length / size);
  const focusedIndex = focus ? rows.indexOf(focus) : -1;
  const page = focusedIndex >= 0 ? Math.floor(focusedIndex / size) + 1 : Math.max(1, Math.min(offset, pages));
  const visible = rows.slice((page - 1) * size, page * size);
  const active = focusedIndex >= 0 ? focus : visible[0];
  const activeDocument = active ?? (focus && scope.includes(focus) ? focus : undefined) ??
    (edition || exactEdition ? scope.find((g) => g.is_current) ?? scope[0] : undefined);
  const editionsWithRows = new Set(rows.map(g => g.edition_id));
  const emptyQueues = expert && (reviewing || !active && Boolean(search))
    ? Array.from(new Map(scope.filter((g) => g.edition_id !== activeDocument?.edition_id &&
        !editionsWithRows.has(g.edition_id) &&
        (byEdition.get(g.edition_id)?.pending ?? 0) > 0).map((g) => [g.edition_id, g])).values())
    : [];
  const editionRow = exactEdition && items.find((item) => item.edition_id === exactEdition);
  const continuationRoot = active?.continues && items.find((g) =>
    g.item_id === active.continues && g.edition_id === active.edition_id);
  function showPoint(id?: string) {
    const next = new URLSearchParams();
    if (exactEdition) next.set("edition", exactEdition);
    if (id) next.set("point", id);
    setParams(next, { replace: true });
  }
  const pointLink = (id: string) => "/guidelines?point=" + enc(id) + (exactEdition ? "&edition=" + enc(exactEdition) : "");
  useEffect(() => {
    if (!focus) return;
    if (!exactEdition && !focus.is_current) setArchive(true);
    if (focusedIndex < 0 && !exactEdition && !reviewing) {
      setSearch("");
      setEdition(null);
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
  }, [focus?.id, focusedIndex, exactEdition, reviewing]);
  useEffect(() => {
    if (list.current && !focus) list.current.scrollTop = 0;
  }, [page, active?.id]);
  useEffect(() => {
    if (passage.current) passage.current.scrollTop = 0;
  }, [active?.id, active?.edition_id]);
  useEffect(() => {
    if (exactEdition) {
      setReview(false);
      setSearch("");
      setEdition(null);
      setOffset(1);
    }
  }, [exactEdition]);
  const reset = () => {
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
      {editionRow && (
        <Alert color="blue">
          <Group justify="space-between" gap="xs">
            <Text size="sm">Публикация из истории · {editionRow.version}</Text>
            <Button size="xs" variant="subtle" onClick={() => { setArchive(false); setParams({}, { replace: true }); }}>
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
          onChange={(e) => {
            setSearch(e.currentTarget.value);
            reset();
          }}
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
          onChange={(v) => {
            setEdition(v);
            reset();
          }}
        />}
      </Group>
      <Group justify="space-between" gap="xs">
        <Text size="sm" c="dimmed">
          {plural(rows.length, "пункт", "пункта", "пунктов")}{" "}
          {onSelect && "· Выбрано " + selected.length + " из " + max}
        </Text>
        {expert && (
          <Checkbox
            label="На рассмотрении"
            checked={reviewing}
            disabled={!checks.data && !reviewing}
            onChange={(e) => {
              setReview(e.currentTarget.checked);
              reset();
            }}
          />
        )}
        {!onSelect && !exactEdition && (
          <Checkbox
            label="Включая архив"
            checked={archived}
            onChange={(e) => {
              setArchive(e.currentTarget.checked);
              reset();
            }}
          />
        )}
        {(search || edition || reviewing) && (
          <Button
            size="xs"
            variant="subtle"
            onClick={() => {
              setSearch("");
              setEdition(null);
              setReview(false);
              reset();
            }}
          >
            Сбросить
          </Button>
        )}
      </Group>
      {expert && activeDocument && documentCheck(activeDocument)}
      {!rows.length && (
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
        {active && (
          <Paper withBorder p="md" className={styles.page + " " + styles.passage} ref={passage} tabIndex={0}
            aria-label="Текст выбранного пункта">
            <Group gap={6} mb="sm">
              <Button className={styles.back} variant="subtle" size="xs" px={6} leftSection={<IconArrowUp size={14} />} onClick={() => {
                const selected = list.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
                const target = selected ?? list.current;
                target?.focus({ preventScroll: true });
                target?.scrollIntoView({ block: "center" });
              }}>К списку</Button>
              {onEdit && active.is_current && (
                <Button variant="light" size="xs" leftSection={<IconPencil size={15} />} onClick={() => onEdit(active)}>
                  Исправить
                </Button>
              )}
              {compact ? <Menu position="bottom-end">
                <Menu.Target>
                  <Button size="xs" variant="default" px={8} leftSection={<IconDots size={16} />}>Ещё</Button>
                </Menu.Target>
                <Menu.Dropdown>
                  {onHistory && <Menu.Item leftSection={<IconHistory size={15} />} onClick={() => onHistory(active)}>
                    История публикаций
                  </Menu.Item>}
                  {active.edition_id && <ExportEdition menu editionId={active.edition_id} code={active.guideline_id} format="csv" />}
                  {onEdit && active.edition_id && <ExportEdition menu editionId={active.edition_id} code={active.guideline_id} format="json" />}
                </Menu.Dropdown>
              </Menu> : <>
                {onHistory && (
                  <Button variant="default" size="xs" leftSection={<IconHistory size={15} />} onClick={() => onHistory(active)}>
                    История публикаций
                  </Button>
                )}
                {active.edition_id && <ExportEdition editionId={active.edition_id} code={active.guideline_id} format="csv" />}
                {onEdit && active.edition_id && <ExportEdition editionId={active.edition_id} code={active.guideline_id} format="json" />}
              </>}
            </Group>
            {pending(active) > 0 && (
              <Button variant="light" color="orange" size="xs" mb="sm"
                onClick={() => onProof?.(active.edition_id, active.item_id)}>
                На рассмотрении · {plural(pending(active), "замечание", "замечания", "замечаний")}
              </Button>
            )}
            <Passage key={active.id} item={active} />
            {continuationRoot && (
              <Anchor
                component={Link}
                size="sm"
                onClick={() => setReview(false)}
                to={pointLink(continuationRoot.id)}
              >
                К началу пункта {active.continues}
              </Anchor>
            )}
            <Group mt="sm">
              {items
                .filter((g) => g.continues === active.item_id && g.edition_id === active.edition_id)
                .map((g) => (
                  <Anchor component={Link} size="sm" key={g.id} to={pointLink(g.id)} onClick={() => setReview(false)}>
                    Продолжение · {g.item_id}
                  </Anchor>
                ))}
            </Group>
          </Paper>
        )}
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
