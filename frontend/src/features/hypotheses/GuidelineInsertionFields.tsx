import { Alert, Button, Group, Paper, Select, Stack, Text } from "@mantine/core";
import { useState } from "react";
import type { GuidelineItem } from "./guidelineDocuments";

export function PointNumber({ id }: { id: string | null }) {
  return id ? <Text size="sm">
    <strong>{id}</strong> — свободный внутренний номер. Он присвоится автоматически.
    Порядок задаёт место вставки. Номера остальных пунктов сохранятся.
  </Text> : <Alert color="orange">Нет места для нового пункта. В редакции может быть до 10 000 пунктов.</Alert>;
}

export function InsertionPosition({ items, value, change, first = false }: {
  items: GuidelineItem[];
  value: string | null;
  change: (id: string) => void;
  first?: boolean;
}) {
  return <Select label="Вставить после" placeholder="Выберите место по оригиналу"
    value={value} onChange={next => { if (next) change(next); }}
    data={[
      ...(first ? [{ value: "first", label: "В начало документа" }] : []),
      ...items.map(row => ({ value: row.id, label: row.id + " · с. " + row.page })),
    ]}
    searchable={items.length > 7} limit={50} allowDeselect={false}
    nothingFoundMessage="Проверьте номер пункта или страницу" />;
}

export function AddGuidelinePoint({ id, items, active, add, cancel }: {
  id: string | null;
  items: GuidelineItem[];
  active?: GuidelineItem;
  add: (after: string | null) => void;
  cancel: () => void;
}) {
  const [after, setAfter] = useState(active?.id ?? "first");
  return <Paper withBorder p="sm">
    <form onSubmit={event => { event.preventDefault(); if (id) add(after === "first" ? null : after); }}>
      <Stack gap="sm">
        <Text fw={650}>Добавить пропущенный пункт</Text>
        <PointNumber id={id} />
        <InsertionPosition items={items} value={after} change={setAfter} first />
        <Group gap="xs">
          <Button type="submit" size="xs" disabled={!id}>Добавить пункт</Button>
          <Button size="xs" variant="default" onClick={cancel}>Отмена</Button>
        </Group>
      </Stack>
    </form>
  </Paper>;
}
