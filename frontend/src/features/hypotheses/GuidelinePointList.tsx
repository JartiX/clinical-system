import { Badge, Button, Group, Select, Stack, Text, TextInput, UnstyledButton } from "@mantine/core";
import { IconPlus, IconSearch } from "@tabler/icons-react";
import { useDeferredValue, useLayoutEffect, useRef, useState } from "react";
import { PageNavigation } from "../../components/PageNavigation";
import { plural } from "../../lib/format";
import { term } from "./board";
import { joinedHeading, type GuidelineItem } from "./guidelineDocuments";
import styles from "./GuidelineEditor.module.css";

type Props = {
  items: GuidelineItem[];
  activeId: string;
  open: (id: string) => void;
  add?: () => void;
  updated: Set<string>;
  added: Set<string>;
  reviewed: Set<string>;
  errorIds: Set<string>;
  reviewChangesOnly: boolean;
  disabled: boolean;
  findings?: Record<string, number>;
};

const pageSize = 10;

export function GuidelinePointList({ items, activeId, open, add, updated, added, reviewed, errorIds, reviewChangesOnly, disabled, findings }: Props) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [offset, setOffset] = useState<number | null>(null);
  const searchCache = useRef(new WeakMap<GuidelineItem, string>());
  const list = useRef<HTMLDivElement>(null);
  const query = useDeferredValue(search);
  const words = term(query).split(/\s+/).filter(Boolean);
  function containsWords(item: GuidelineItem) {
    if (!words.length) return true;
    let text = searchCache.current.get(item);
    if (text === undefined) {
      text = term([item.id, "с. " + item.page, item.section_no, item.section, item.text, item.comment].join(" "));
      searchCache.current.set(item, text);
    }
    return words.every((word) => text.includes(word));
  }
  const matches = items.filter((item) =>
    containsWords(item) && (
      filter === "all" ||
      filter === "pending" && !!findings?.[item.id] ||
      filter === "changed" && (updated.has(item.id) || added.has(item.id)) ||
      filter === "unreviewed" && !reviewed.has(item.id) && (!reviewChangesOnly || updated.has(item.id) || added.has(item.id)) ||
      filter === "heading" && joinedHeading(item.section) !== item.section ||
      filter === "errors" && errorIds.has(item.id)
    ),
  );
  const pages = Math.ceil(matches.length / pageSize);
  const viewedIndex = matches.findIndex((item) => item.id === activeId);
  const page = Math.max(1, Math.min(pages, offset ?? (Math.floor(viewedIndex / pageSize) + 1)));
  useLayoutEffect(() => {
    const box = list.current;
    const active = box?.querySelector('[aria-current="true"]');
    if (!active || !box) return;
    const bounds = box.getBoundingClientRect();
    const row = active.getBoundingClientRect();
    if (row.top < bounds.top) box.scrollTop -= bounds.top - row.top;
    else if (row.bottom > bounds.bottom) box.scrollTop += row.bottom - bounds.bottom;
  }, [page, activeId, viewedIndex]);
  const filters = [
    { value: "all", label: "Все пункты" },
    ...(filter === "pending" || findings && Object.keys(findings).length ? [{ value: "pending", label: "На рассмотрении" }] : []),
    { value: "changed", label: "Пункты с правками" },
    { value: "unreviewed", label: reviewChangesOnly ? "Правки без сверки" : "Без отметки о сверке" },
    { value: "heading", label: "Возможный разрыв заголовка" },
    ...(errorIds.size || filter === "errors" ? [{ value: "errors", label: "Поля с ошибками" }] : []),
  ];
  return (
    <Stack gap="xs" className={styles.navigator}>
      <div className={styles.filters}>
        <Stack gap="xs">
          <Group justify="space-between" gap="xs">
            <Text size="sm" fw={650}>Пункты</Text>
            {add && (
              <Button variant="subtle" size="compact-xs" leftSection={<IconPlus size={14} />} onClick={add} disabled={disabled}>
                Добавить пункт
              </Button>
            )}
          </Group>
          <TextInput
            aria-label="Поиск по пунктам черновика"
            placeholder="Номер, раздел или фраза"
            value={search}
            leftSection={<IconSearch size={16} />}
            onChange={(event) => { setSearch(event.currentTarget.value); setOffset(null); }}
          />
          <Select
            aria-label="Фильтр пунктов"
            data={filters}
            value={filter}
            allowDeselect={false}
            onChange={(value) => { setFilter(value ?? "all"); setOffset(null); }}
          />
          <Text c="dimmed" size="xs" aria-live="polite">
            {plural(matches.length, "пункт", "пункта", "пунктов")}
          </Text>
        </Stack>
      </div>
      {matches.length ? (
        <div className={styles.pointList} key={page} ref={list}>
          {matches.slice((page - 1) * pageSize, page * pageSize).map((item) => (
            <UnstyledButton
              key={item.id}
              onClick={() => { open(item.id); setOffset(null); }}
              aria-current={item.id === activeId ? "true" : undefined}
              aria-label={`Открыть пункт ${item.id}, страница ${item.page}`}
              className={styles.point}
            >
              <Group gap={5} justify="space-between">
                <Text size="xs" fw={700}>{item.id} <Text span c="dimmed" fw={400}>· с. {item.page}</Text></Text>
                {errorIds.has(item.id)
                  ? <Badge color="red" variant="light">Проверьте поля</Badge>
                  : reviewed.has(item.id)
                    ? <Badge color="teal" variant="light">Сверен</Badge>
                    : added.has(item.id)
                      ? <Badge variant="light">Добавлен</Badge>
                      : updated.has(item.id) && <Badge variant="light">Исправлен</Badge>}
              </Group>
              {!!findings?.[item.id] && <Text size="xs" fw={600} c="orange">На рассмотрении · {findings[item.id]}</Text>}
              <Text size="sm" className={styles.preserved} mt={4}>{item.section_no} · {item.section || "Заголовок не указан"}</Text>
            </UnstyledButton>
          ))}
        </div>
      ) : <Text size="sm" c="dimmed" px="sm" pb="sm">Нет пунктов с такими условиями поиска.</Text>}
      {pages > 1 && <PageNavigation value={page} total={pages}
        className={styles.pager} onChange={setOffset} />}
    </Stack>
  );
}
