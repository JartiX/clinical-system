import { Alert, Anchor, Badge, Button, Checkbox, Group, Mark, Modal, Paper, Select, Stack, Text, TextInput } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { enc, http } from "../../api/client";
import { keys, useDocument } from "../../api/queries";
import { formatDate, nameKey } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import type { Overview } from "./facts";

const kinds = {
  reference: "Возможная отсылка",
  discrepancy: "Возможное расхождение",
  change: "Изменение во времени",
  subject: "Проверить, о ком речь",
  plan_actual: "Назначение и фактический приём",
};
type Source = { doc_id: string; fragment_id: string; start: number; end: number; before: string; quote: string; after: string };
type Result = { links: { kind: keyof typeof kinds; first: Source; second: Source }[]; discarded: number; error?: string };
type Props = { code: string; plan: Overview["model_plan"]; route: string; busy: boolean };
type Pick = { id: string; text: string; doc: string; ordinal: number };

export function ContextLinks(props: Props) {
  const [opened, setOpened] = useState(false);
  return (
    <Group>
      <Button size="xs" variant="light" disabled={props.busy} onClick={() => setOpened(true)}>
        Сопоставить фрагменты
      </Button>
      <Text size="xs" c="dimmed">Связи между репликами и документами</Text>
      {opened && <Workspace {...props} close={() => setOpened(false)} />}
    </Group>
  );
}

function Workspace({ code, plan, route, busy, close }: Props & { close: () => void }) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const [active, setActive] = useState<string | null>(plan[0]?.id ?? null);
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<Pick[]>([]);
  const [page, setPage] = useState(0);
  const doc = useDocument(active ?? undefined, code);
  const options = plan.map((item, index) => ({
    value: item.id,
    label: [index + 1 + ". " + item.title, item.date && formatDate(item.date)].filter(Boolean).join(" · "),
  }));
  const title = (id: string) => options.find((opt) => opt.value === id)?.label;
  const assist = useMutation({
    mutationFn: () => http.post<Result>("/api/patients/" + enc(code) + "/context-links", {
      fragment_ids: picked.map((row) => row.id),
    }),
    onSettled: () => client.invalidateQueries({ queryKey: keys.history(code) }),
  });
  const pending = busy || assist.isPending;
  const fragments = useMemo(() => {
    const chars = Array.from(doc.data?.text ?? "");
    return (doc.data?.fragments ?? []).map((row) => ({
      ...row, text: chars.slice(row.start, row.end).join(""),
    }));
  }, [doc.data]);
  const items = fragments.filter((row) => row.text.trim() && nameKey(row.text).includes(nameKey(search)));
  const total = picked.reduce((sum, item) => sum + Array.from(item.text).length, 0);
  const stale = picked.some((row) => !title(row.doc));
  const toggle = (item: Pick) => {
    assist.reset();
    setPicked((current) => current.some((row) => row.id === item.id)
      ? current.filter((row) => row.id !== item.id) : [...current, item]);
  };
  return (
    <Modal opened size="xl" fullScreen={mobile} title="Сопоставить фрагменты" closeButtonProps={{ "aria-label": "Закрыть" }}
      onClose={() => !assist.isPending && close()}>
      <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
        <Text size="sm">
          Выберите от 2 до 12 фрагментов одной карты. Можно менять документ и добавлять реплики из других визитов.
          В карту ничего не записывается.
        </Text>
        <Select searchable label="Документ" allowDeselect={false} value={active} data={options}
          onChange={(v) => { setActive(v); setSearch(""); setPage(0); }} />
        <TextInput label="Найти в документе" value={search} onChange={(e) => { setSearch(e.currentTarget.value); setPage(0); }} />
        {doc.error && <Alert color="red">{doc.error.message}</Alert>}
        {!doc.isLoading && !items.length && <Text c="dimmed" size="sm">Подходящих фрагментов нет.</Text>}
        <Stack gap="xs" mah={260} style={{ overflowY: "auto" }}>
          {items.slice(page * 20, page * 20 + 20).map((row) => {
            const checked = picked.some((x) => x.id === row.id);
            return (
              <Checkbox key={row.id} checked={checked} disabled={pending || (!checked && picked.length >= 12)}
                label={<Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{row.text}</Text>}
                onChange={() => toggle({ ...row, doc: active! })} />
            );
          })}
        </Stack>
        {items.length > 20 && <Group gap="xs">
          <Button size="xs" variant="default" disabled={!page} onClick={() => setPage(page - 1)}>Назад</Button>
          <Text size="sm">{page + 1} из {Math.ceil(items.length / 20)}</Text>
          <Button size="xs" variant="default" disabled={(page + 1) * 20 >= items.length} onClick={() => setPage(page + 1)}>Дальше</Button>
        </Group>}
        <Text fw={600} size="sm">Выбрано {picked.length} из 12 · {total.toLocaleString("ru-RU")} из 14 000 символов</Text>
        {picked.map((row) => (
          <Group key={row.id} gap="xs" justify="space-between">
            <Text size="xs">{title(row.doc) ?? "Документ изменён"} · Фрагмент {row.ordinal + 1}</Text>
            <Anchor size="xs" component="button" disabled={pending} onClick={() => toggle(row)}>Убрать</Anchor>
          </Group>
        ))}
        {total > 14000 && <Alert color="orange">Уберите часть текста, чтобы уложиться в лимит.</Alert>}
        {stale && <Alert color="orange">Источники изменились. Обновите выбор.</Alert>}
        <Text size="sm" c="dimmed">{route} · Один запрос. Модель получит только выбранные фрагменты, типы и даты документов. Внешний вызов может быть платным.</Text>
        <Button loading={assist.isPending} disabled={pending || stale || picked.length < 2 || total > 14000} onClick={() => assist.mutate()}>
          Найти связи
        </Button>
        {assist.error && <Alert color="red">{assist.error.message}</Alert>}
        {assist.data?.error && <Alert color="orange">{assist.data.error}</Alert>}
        {!stale && assist.data && !assist.data.error && (
          <Stack gap="sm" role="status">
            <Text fw={600} size="sm">{assist.data.links.length ? "Проверьте предложенные связи по источникам" : "Связей с проверяемыми цитатами не найдено"}</Text>
            {!!assist.data.discarded && <Text size="sm" c="dimmed">Не прошли проверку — {assist.data.discarded}</Text>}
            {assist.data.links.map((row, i) => (
              <Paper withBorder p="sm" key={i}>
                <Badge variant="light" color="grape">{kinds[row.kind]}</Badge>
                {[row.first, row.second].map((s) => (
                  <Stack key={s.fragment_id} gap={4} mt="xs">
                    <Anchor component={Link} size="sm"
                      to={"/patients/" + enc(code) + "/documents/" + s.doc_id + "?start=" + s.start + "&end=" + s.end}>
                      {title(s.doc_id)}
                    </Anchor>
                    <Text size="sm" style={{whiteSpace: "pre-wrap"}}>{s.before}<Mark>{s.quote}</Mark>{s.after}</Text>
                  </Stack>
                ))}
              </Paper>
            ))}
          </Stack>
        )}
      </Stack>
    </Modal>
  );
}
