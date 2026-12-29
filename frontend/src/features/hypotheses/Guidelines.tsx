import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  Pagination,
  Paper,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconBook2, IconHistory, IconPencil, IconSearch } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { enc } from "../../api/client";
import { plural } from "../../lib/format";
import { useUser } from "../access/session";
import { term, useGuidelines, type Guideline } from "./board";
import { ImportGuidelines, type GuidelineWorkspaceRequest } from "./ImportGuidelines";
import { ExportEdition, GuidelineHistoryDialog } from "./GuidelineHistory";
import styles from "./Workspace.module.css";

export const reference = (item: Guideline) => item.version + " · " + item.item_id + " · с. " + item.page;

export function Passage({ item }: { item: Guideline }) {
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
        <Badge variant="light" tt="none" color="teal">
          УДД {item.udd}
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
      {item.comment && (
        <>
          <Text size="sm" fw={600}>
            Комментарий к рекомендации
          </Text>
          <Text size="sm" className={styles.body}>
            {item.comment}
          </Text>
        </>
      )}
      <Text size="xs" c="dimmed">
        Источник · {item.source_file} · с. {item.page}
      </Text>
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
  onHistory?: (item: Guideline) => void;
};
export function Library({ items, selected = [], onSelect, max = 100, onEdit, onHistory }: BrowserProps) {
  const [params, setParams] = useSearchParams();
  const passage = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [edition, setEdition] = useState<string | null>(null);
  const [archive, setArchive] = useState(false);
  const [offset, setOffset] = useState(1);
  const point = params.get("point");
  const exactEdition = !onSelect ? params.get("edition") : null;
  const focus = !onSelect && point ? items.find((item) => item.id === point) : undefined;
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
  const rows = items.filter(
    (g) =>
      (exactEdition ? g.edition_id === exactEdition : archived || g.is_current) &&
      (!edition || Boolean(exactEdition) || g.guideline_id === edition) &&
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
  const active = focus ?? visible[0];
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
  function revealPassage() {
    if (window.matchMedia("(max-width: 72em)").matches) {
      passage.current?.focus({ preventScroll: true });
      passage.current?.scrollIntoView({ block: "start" });
    }
  }
  useEffect(() => {
    if (!focus) return;
    if (focusedIndex < 0 && !exactEdition) {
      setSearch("");
      setEdition(null);
      setOffset(1);
    }
    revealPassage();
  }, [focus?.id, focusedIndex, exactEdition]);
  useEffect(() => {
    if (exactEdition) {
      setSearch("");
      setEdition(null);
      setOffset(1);
    }
  }, [exactEdition]);
  const reset = () => {
    setOffset(1);
    if (!onSelect && point) showPoint();
  };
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
          renderOption={({ option }) => (
            <Stack gap={2} miw={0}>
              <Text size="sm" fw={550}>{documents.find((doc) => doc.guideline_id === option.value)?.title}</Text>
              <Text size="xs" c="dimmed">{option.label} · {documents.find((doc) => doc.guideline_id === option.value)?.version}</Text>
            </Stack>
          )}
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
        {(search || edition) && (
          <Button
            size="xs"
            variant="subtle"
            onClick={() => {
              setSearch("");
              setEdition(null);
              reset();
            }}
          >
            Сбросить
          </Button>
        )}
      </Group>
      {!rows.length && (
        <Text size="sm" c="dimmed">
          {!items.length ? "Рекомендации ещё не загружены." : "Нет совпадений. Измените условия поиска."}
        </Text>
      )}
    </Stack>
  );
  const pager = pages > 1 && (
    <Pagination
      value={page}
      total={pages}
      size="sm"
      siblings={0}
      onChange={(v) => {
        setOffset(v);
        if (!onSelect) showPoint();
      }}
    />
  );
  if (onSelect)
    return (
      <Stack gap="xs" className={styles.page}>
        {filter}
        <div className={styles.scroll} key={page}>
          {visible.map((g) => (
            <div key={g.id} className={styles.detail}>
              <Checkbox
                checked={selected.includes(g.id)}
                label={reference(g)}
                disabled={selected.length >= max && !selected.includes(g.id)}
                onChange={(e) =>
                  onSelect(e.currentTarget.checked ? [...selected, g.id] : selected.filter((k) => k !== g.id))
                }
              />
              <details className={styles.detail}>
                <summary>
                  {g.title} · {g.section_no} {g.section}
                </summary>
                <Passage item={g} />
              </details>
            </div>
          ))}
        </div>
        {pager}
      </Stack>
    );
  return (
    <Stack className={styles.page}>
      {filter}
      {point && !focus && <Alert color="orange">Запрошенный пункт недоступен. Выберите другой из списка.</Alert>}
      <div className={styles.split}>
        <div className={styles.panel} key={page} ref={list} tabIndex={-1}>
          {visible.map((g) => (
            <UnstyledButton
              key={g.id}
              className={styles.item}
              data-active={active?.id === g.id}
              aria-pressed={active?.id === g.id}
              onClick={() => {
                if (g.id === point) revealPassage();
                else showPoint(g.id);
              }}
            >
              <Text size="xs" c="dimmed">
                {!g.is_current && "Архив · "}
                {reference(g)}
              </Text>
              <Text size="sm" fw={600} mt={4}>
                {g.title}
              </Text>
              <Text size="sm" mt={2}>
                {g.section_no} {g.section}
              </Text>
            </UnstyledButton>
          ))}
          <Group p="sm" justify="center">{pager}</Group>
        </div>
        {active && (
          <Paper withBorder p="md" className={styles.page} ref={passage} tabIndex={-1}
            aria-label="Текст выбранного пункта">
            <Button className={styles.back} variant="subtle" size="xs" mb="sm" onClick={() => {
              const selected = list.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
              const target = selected ?? list.current;
              target?.focus({ preventScroll: true });
              target?.scrollIntoView({ block: "center" });
            }}>К списку пунктов</Button>
            <Group gap="xs" mb="sm">
              {onEdit && active.is_current && (
                <Button variant="light" size="xs" leftSection={<IconPencil size={15} />} onClick={() => onEdit(active)}>
                  Исправить
                </Button>
              )}
              {onHistory && (
                <Button variant="default" size="xs" leftSection={<IconHistory size={15} />} onClick={() => onHistory(active)}>
                  История публикаций
                </Button>
              )}
              {active.edition_id && <ExportEdition editionId={active.edition_id} code={active.guideline_id} format="csv" />}
              {onEdit && active.edition_id && <ExportEdition editionId={active.edition_id} code={active.guideline_id} format="json" />}
            </Group>
            <Passage item={active} />
            {continuationRoot && (
              <Anchor
                component={Link}
                size="sm"
                to={pointLink(continuationRoot.id)}
              >
                К началу пункта {active.continues}
              </Anchor>
            )}
            <Group mt="sm">
              {items
                .filter((g) => g.continues === active.item_id && g.edition_id === active.edition_id)
                .map((g) => (
                  <Anchor component={Link} size="sm" key={g.id} to={pointLink(g.id)}>
                    Продолжение · {g.item_id}
                  </Anchor>
                ))}
            </Group>
          </Paper>
        )}
      </div>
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
