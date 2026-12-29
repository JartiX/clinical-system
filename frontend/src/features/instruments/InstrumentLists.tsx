import { ActionIcon, Button, Group, Pagination, Paper, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { IconPlus, IconSearch, IconTrash } from "@tabler/icons-react";
import { useState } from "react";
import { nameKey, plural } from "../../lib/format";
import { itemCount, type Change } from "./instruments";
import styles from "./Instruments.module.css";

const pageSize = 10;

export function ItemList({ items, change, fixed }: {
  items: string[]; change?: (items: string[]) => void; fixed?: boolean;
}) {
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  // Запоминаем совпадения до следующего поиска. Строка остаётся на месте во время правки текста.
  const [matches, setMatches] = useState<number[]>();
  const indices = matches ?? items.map((_, i) => i);
  const total = Math.ceil(indices.length / pageSize);
  const current = Math.min(page, Math.max(total, 1));
  function search(text: string) {
    setPage(1);
    setQuery(text);
    const key = nameKey(text);
    setMatches(key ? items.flatMap((item, i) =>
      (String(i + 1) === key || nameKey(item).includes(key)) ? [i] : []) : undefined);
  }
  return <Stack gap="sm">
    <TextInput value={query} onChange={e => search(e.currentTarget.value)}
      leftSection={<IconSearch size={16} />} placeholder="Номер или текст пункта" aria-label="Поиск пункта" />
    <Group justify="space-between" gap="xs">
      <Text size="sm" fw={600}>{matches ? "Найдено " + matches.length + " из " + items.length : itemCount(items.length)}</Text>
      {matches && <Button variant="subtle" size="xs" onClick={() => search("")}>Сбросить поиск</Button>}
      {total > 1 && <Pagination total={total} value={current} onChange={setPage} size="sm" siblings={0} />}
    </Group>
    {!indices.length && <Text size="sm" c="dimmed">Измените запрос или сбросьте поиск.</Text>}
    {indices.slice((current - 1) * pageSize, current * pageSize).map(i =>
      <div key={i} className={styles.item}>
        <Text size="sm" c="dimmed" pt={change ? 8 : 0} ta="right">{i + 1}.</Text>
        {change ? <Textarea aria-label={"Пункт " + (i + 1)} autosize minRows={1} maxLength={1000}
          placeholder="Формулировка пункта" value={items[i]} onChange={e => {
            const next = [...items];
            next[i] = e.currentTarget.value;
            change(next);
          }} /> : <Text size="sm" className={styles.freeText}>{items[i]}</Text>}
        {change && !fixed && <ActionIcon size="lg" variant="subtle" color="red" disabled={items.length === 1}
          aria-label={"Удалить пункт " + (i + 1)} onClick={() => {
            if (items[i] && !window.confirm("Удалить пункт " + (i + 1) + "? Номера следующих пунктов изменятся.")) return;
            change(items.filter((_, n) => n !== i));
            if (matches) search("");
          }}><IconTrash size={16} /></ActionIcon>}
      </div>)}
    {change && !fixed && items.length < 500 && <Button variant="light" leftSection={<IconPlus size={16} />}
      onClick={() => {
        search("");
        setPage(Math.ceil((items.length + 1) / pageSize));
        change([...items, ""]);
      }}>Добавить пункт</Button>}
  </Stack>;
}

export function ReviewList({ rows, afterLabel }: { rows: Change[]; afterLabel: string }) {
  const [page, setPage] = useState(1);
  if (!rows.length) return <Text c="dimmed" size="sm">Различий с действующей версией нет.</Text>;
  return <Stack gap="xs">
    <Group justify="space-between" gap="xs">
      <Text fw={600} size="sm">{plural(rows.length, "изменение", "изменения", "изменений")}</Text>
      {rows.length > pageSize && <Pagination total={Math.ceil(rows.length / pageSize)} size="sm" siblings={0}
        value={page} onChange={setPage} />}
    </Group>
    <Paper withBorder>
      {rows.slice((page - 1) * pageSize, page * pageSize).map(row =>
        <div key={row.field} className={styles.comparison}>
          <Text size="sm" fw={600} mb={4}>{row.field}</Text>
          <div className={styles.values}>
            {row.before !== undefined && <div>
              <Text size="xs" c="dimmed">Действующая версия</Text>
              <Text size="sm" className={styles.freeText}>{row.before}</Text>
            </div>}
            <div>
              <Text size="xs" c="var(--accent)">{afterLabel}</Text>
              {row.after === undefined ? <Text size="sm" c="red">Удалено</Text> :
                <Text size="sm" className={styles.freeText}>{row.after}</Text>}
            </div>
          </div>
        </div>)}
    </Paper>
  </Stack>;
}
