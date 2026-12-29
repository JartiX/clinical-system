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
import { IconBook2, IconSearch } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { enc } from "../../api/client";
import { plural } from "../../lib/format";
import { term, useGuidelines, type Guideline } from "./board";
import { ImportGuidelines } from "./ImportGuidelines";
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

type BrowserProps = { items: Guideline[]; selected?: string[]; onSelect?: (ids: string[]) => void; max?: number };
export function Library({ items, selected = [], onSelect, max = 100 }: BrowserProps) {
  const [params, setParams] = useSearchParams();
  const passage = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [edition, setEdition] = useState<string | null>(null);
  const [archive, setArchive] = useState(false);
  const [offset, setOffset] = useState(1);
  const documents = useMemo(
    () =>
      Array.from(
        new Map(
          items.filter((i) => i.is_current).map((g) => [g.guideline_id, { value: g.guideline_id, label: g.version }]),
        ).values(),
      ),
    [items],
  );
  const words = term(search).split(/\s+/).filter(Boolean);
  const rows = items.filter(
    (g) =>
      (archive || g.is_current) &&
      (!edition || g.guideline_id === edition) &&
      words.every((word) =>
        term(
          [g.title, g.version, g.guideline_id, g.section, g.source_section, g.section_no, g.item_id, g.text, g.comment].join(" "),
        ).includes(word),
      ),
  );
  const size = onSelect ? 5 : 10;
  const point = params.get("point");
  const focus = !onSelect && point ? items.find((i) => i.id === point) : undefined;
  const pages = Math.ceil(rows.length / size);
  const focusedIndex = focus ? rows.indexOf(focus) : -1;
  const page = focusedIndex >= 0 ? Math.floor(focusedIndex / size) + 1 : Math.max(1, Math.min(offset, pages));
  const visible = rows.slice((page - 1) * size, page * size);
  const active = focus ?? visible[0];
  function revealPassage() {
    if (window.matchMedia("(max-width: 72em)").matches) {
      passage.current?.focus({ preventScroll: true });
      passage.current?.scrollIntoView({ block: "start" });
    }
  }
  useEffect(() => {
    if (focus) revealPassage();
  }, [focus?.id]);
  const reset = () => {
    setOffset(1);
    if (!onSelect && point) setParams({}, { replace: true });
  };
  const filter = (
    <Stack gap="xs">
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
        <Select
          aria-label="Рекомендация"
          clearable
          placeholder="Все рекомендации"
          style={{ flex: "1 1 195px" }}
          data={documents}
          renderOption={({ option }) => (
            <Stack gap={2} miw={0}>
              <Text size="sm" fw={550}>{items.find(g => g.guideline_id === option.value && g.is_current)?.title}</Text>
              <Text size="xs" c="dimmed">{option.label}</Text>
            </Stack>
          )}
          value={edition}
          onChange={(v) => {
            setEdition(v);
            reset();
          }}
        />
      </Group>
      <Group justify="space-between" gap="xs">
        <Text size="sm" c="dimmed">
          {plural(rows.length, "пункт", "пункта", "пунктов")}{" "}
          {onSelect && "· Выбрано " + selected.length + " из " + max}
        </Text>
        {!onSelect && (
          <Checkbox
            label="Включая архив"
            checked={archive}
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
        if (!onSelect) setParams({}, { replace: true });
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
                else setParams({ point: g.id }, { replace: true });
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
            <Passage item={active} />
            {active.continues && (
              <Anchor
                component={Link}
                size="sm"
                to={
                  "/guidelines?point=" +
                  enc(active.id.replace(":" + active.item_id + ":", ":" + active.continues + ":"))
                }
              >
                К началу пункта {active.continues}
              </Anchor>
            )}
            <Group mt="sm">
              {items
                .filter((g) => g.continues === active.item_id && g.id.split(":")[2] === active.id.split(":")[2])
                .map((g) => (
                  <Anchor component={Link} size="sm" key={g.id} to={"/guidelines?point=" + enc(g.id)}>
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
  return (
    <Stack className={styles.page}>
      <Group justify="space-between">
        <Group gap="sm" wrap="nowrap" miw={0}>
          <IconBook2 size={25} color="var(--accent)" style={{ flex: "none" }} />
          <Title order={1} size="h2">
            Клинические рекомендации
          </Title>
        </Group>
        <ImportGuidelines />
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
        <Library items={lib.data} />
      )}
    </Stack>
  );
}
