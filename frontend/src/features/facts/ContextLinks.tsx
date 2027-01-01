import { Alert, Anchor, Button, Group, Loader, Mark, Modal, Paper, SimpleGrid, Stack, Select, Text } from "@mantine/core";
import { IconLink } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc, http } from "../../api/client";
import { formatDate, plural } from "../../lib/format";
import { useIsMobile } from "../../lib/useIsMobile";
import type { Overview } from "./facts";
import styles from "./ContextLinks.module.css";

const kinds = {
  reference: "Возможная отсылка",
  discrepancy: "Возможное расхождение",
  change: "Изменение во времени",
  subject: "Проверить, о ком речь",
  plan_actual: "Назначение и фактический приём",
};

const notices: Partial<Record<Result["status"], string>> = {
  none: "Подбор ещё не выполнялся.",
  stale: "Документы изменились после подбора.",
  failed: "Не удалось подобрать связи.",
};

type Kind = keyof typeof kinds;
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
};
type Result = {
  links: { kind: Kind; first: Source; second: Source }[];
  status: "none" | "ready" | "partial" | "failed" | "empty" | "stale";
  documents: number;
  discarded: number;
  failed_batches?: number;
  skipped_fragments?: boolean;
};
type Props = {
  code: string;
  plan: Overview["model_plan"];
  modelAvailable: boolean;
  busy: boolean;
};

export function ContextLinks({ code, plan, modelAvailable, busy }: Props) {
  const [opened, setOpened] = useState(false);
  const mobile = useIsMobile();
  const result = useQuery({
    queryKey: ["patient", code, "context-links"],
    queryFn: () => http.get<Result>("/api/patients/" + enc(code) + "/context-links"),
  });
  const data = result.isError ? undefined : result.data;
  const open = () => {
    setOpened(true);
    if (!result.isFetching) void result.refetch();
  };
  return (
    <>
      <Button size="xs" variant="light" leftSection={<IconLink size={16} aria-hidden />}
        aria-haspopup="dialog" onClick={open}>
        Связи в документах{data && " · " + data.links.length}
      </Button>
      {opened && (
        <Modal opened fullScreen={mobile} size="xl" title="Связи в документах"
          closeButtonProps={{ "aria-label": "Закрыть" }} onClose={() => setOpened(false)}>
          <Stack gap="sm" className={styles.content}>
            {busy && <Text size="sm" c="dimmed" role="status">Идёт обработка документов. Список обновится после её завершения.</Text>}
            {!data && result.isFetching && (
              <Group gap="xs" role="status"><Loader size="xs" /><Text size="sm">Загружаем связи…</Text></Group>
            )}
            {result.isError && !result.isFetching && (
              <Alert color="orange" title="Не удалось загрузить связи">
                <Button size="xs" variant="default" onClick={() => void result.refetch()}>Повторить загрузку</Button>
              </Alert>
            )}
            {data && <LinkResults code={code} plan={plan} modelAvailable={modelAvailable} data={data} />}
          </Stack>
        </Modal>
      )}
    </>
  );
}

function LinkResults({ code, plan, modelAvailable, data }: Omit<Props, "busy"> & { data: Result }) {
  const [filter, setFilter] = useState<string>("all");
  const { status, links, documents, discarded } = data;
  const byId = new Map(plan.map(item => [item.id, item]));
  const availableKinds = new Set(links.map(row => row.kind));
  const options = [
    { value: "all", label: "Все виды" },
    ...Object.entries(kinds).filter(([kind]) => availableKinds.has(kind as Kind)).map(([value, label]) => ({ value, label })),
  ];
  const selectedKind = options.some(option => option.value === filter) ? filter : "all";
  const visible = selectedKind === "all" ? links : links.filter(row => row.kind === selectedKind);
  const notice = notices[status];

  return (
    <>
      {notice && (
        <Alert color={status === "none" ? "blue" : "orange"}>
          {notice} {modelAvailable
            ? "Связи подбираются автоматически при извлечении фактов с моделью по выбранным документам."
            : "Для этой карты сейчас недоступно извлечение с моделью."}
        </Alert>
      )}
      {status === "partial" && !!data.failed_batches &&
        <Alert color="orange">Часть запросов не завершилась. Ниже сохранённые результаты.</Alert>}
      {documents > 0 && (
        <Text size="sm" c="dimmed">
          Последний разбор · {plural(documents, "документ", "документа", "документов")}.
          {" "}Система выбирает фрагменты с возможными связями.
          {data.skipped_fragments && " Часть фрагментов исключена до отправки из-за ограничений на передачу или размер текста."}
        </Text>
      )}
      {discarded > 0 && (
        <Text size="sm" c="dimmed">Не прошли проверку цитат — {discarded}.</Text>
      )}
      {!links.length && (status === "empty" || status === "partial") && (
        <Text size="sm">Связей с проверяемыми цитатами не найдено.</Text>
      )}
      {links.length > 0 && (
        <>
          <Text size="sm">Модель предложила эти связи. Сверьте каждую пару по источникам.</Text>
          <Select label="Вид связи" data={options} value={selectedKind} allowDeselect={false}
            onChange={value => setFilter(value ?? "all")} maw={360} />
          <Stack component="ul" gap="sm" className={styles.items}>
            {visible.map(({ kind, first, second }) => (
              <Paper component="li" withBorder p="sm" key={`${kind}:${first.fragment_id}:${first.start}:${second.fragment_id}:${second.start}`}>
                <Text size="sm" fw={600} mb="xs">{kinds[kind]}</Text>
                <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
                  {[first, second].map(source => {
                    const doc = byId.get(source.doc_id);
                    return <LinkSource key={source.fragment_id} code={code} source={source}
                      title={doc?.title ?? source.title ?? "Документ"} date={doc ? doc.date : source.date} />;
                  })}
                </SimpleGrid>
              </Paper>
            ))}
          </Stack>
        </>
      )}
    </>
  );
}

function LinkSource({ code, source, title, date }: {
  code: string; source: Source; title: string; date?: string | null;
}) {
  const url = `/patients/${enc(code)}/documents/${enc(source.doc_id)}?start=${source.start}&end=${source.end}`;
  return (
    <Stack gap={4} miw={0}>
      <Text size="sm">
        <Anchor inherit component={Link} to={url}>{title}</Anchor>
        {date && <Text span size="xs" c="dimmed"> · {formatDate(date)}</Text>}
      </Text>
      <Text component="blockquote" size="sm" className={styles.quote}>
        {source.before}<Mark>{source.quote}</Mark>{source.after}
      </Text>
    </Stack>
  );
}
