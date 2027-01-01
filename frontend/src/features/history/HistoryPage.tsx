import { Badge, Card, Group, Loader, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useEffect } from "react";
import { useParams } from "react-router-dom";
import { useHistory, useVocabulary } from "../../api/queries";
import type { Activity, ActivityKind, VocabularyEntry } from "../../api/types";
import { formatDate, formatDateTime } from "../../lib/format";
import { useIsCompact } from "../../lib/useIsMobile";
import { comparisonLabels, statuses, runSummary, type ComparisonDecision } from "../facts/facts";
import { statusLabels, type Status } from "../hypotheses/board";

const KINDS: Record<ActivityKind, { label: string; color: string }> = {
  ingest: { label: "приём файлов", color: "indigo" },
  extraction: { label: "извлечение фактов", color: "blue" },
  fact_review: { label: "проверка факта", color: "teal" },
  measurement_review: { label: "проверка опросника", color: "teal" },
  hypothesis: { label: "гипотеза", color: "indigo" },
  suggestion: { label: "поиск гипотез", color: "grape" },
  comparison_review: { label: "сверка записей", color: "blue" },
  context_assist: { label: "связи фрагментов", color: "blue" },
  context_review: { label: "проверка связи", color: "teal" },
  fragment_assist: { label: "разбор фрагмента", color: "blue" },
  fact_assist: { label: "сопоставление фактов", color: "blue" },
  hint_review: { label: "проверка подсказки", color: "teal" },
  extraction_review: { label: "сверка извлечения", color: "blue" },
  comparison_assist: { label: "анализ контекста", color: "blue" },
  manual_edit: { label: "правка", color: "grape" },
  retract: { label: "отзыв файла", color: "orange" },
  restore: { label: "возврат файла", color: "teal" },
  delete: { label: "удаление файла", color: "red" },
};

const AGENTS: Record<string, string> = { ingest: "импорт", web: "интерфейс", api: "интерфейс", cli: "командная строка", local: "автоматически" };

const FIELD_LABELS: Record<string, string> = { doc_date: "дата", doc_type: "вид", specialty: "специальность" };

// поле правки -> вид справочника, из которого берутся подписи
const FIELD_KINDS: Record<string, string> = { doc_type: "document_type", specialty: "specialty" };

function describe(a: Activity, vocabulary: VocabularyEntry[]): string {
  switch (a.kind) {
    case "fragment_assist":
    case "fact_assist":
      return a.status === "failed" ? "Не удалось завершить разбор" :
        (a.kind === "fragment_assist" ? "Подсказок" : "Вопросов для сверки") + " · " + a.report?.count;
    case "hint_review":
      return a.report?.decision === "restore" ? "Подсказка возвращена" :
        a.report?.decision === "dismiss" ? "Подсказка снята" :
        a.report?.decision === "other" ? "Сведения о другом человеке" : "Факт направлен на проверку";
    case "extraction_review":
      return "Предложения сверены с источниками. Решения врача сохранены.";
    case "comparison_review":
      return (comparisonLabels[a.report?.decision as ComparisonDecision] ?? "Сверено") + " · записей " + a.report?.count;
    case "context_assist":
      if (a.report?.checkpoint) return "Сохранён промежуточный результат поиска связей";
      return a.status === "failed" ? "Не удалось сопоставить фразы" : "Предложено связей · " + a.report?.count;
    case "context_review":
      return "Решение по связи в документах";
    case "comparison_assist":
      return a.status === "failed" ? "Не удалось сверить контекст" : "Сопоставлены две цитаты";
    case "hypothesis":
      return (statusLabels[a.report?.status as Status] ?? "Сохранено") + " · версия " + a.report?.version;
    case "suggestion":
      return a.status === "failed" ? "Не удалось получить предложения" : "Предложений на проверку: " + (a.report?.count ?? 0);
    case "extraction":
      return runSummary(a.status, a.report);
    case "measurement_review":
    case "fact_review": {
      const report = a.report ?? {};
      const decision = statuses[report.status as keyof typeof statuses] ?? "Проверено";
      return `${decision} · версия ${report.version ?? "—"}`;
    }
    case "manual_edit": {
      const show = (field: string, value: string | null) => {
        if (value === null) return "—";
        if (field === "doc_date") return formatDate(value);
        return vocabulary.find((v) => v.kind === FIELD_KINDS[field] && v.code === value)?.label ?? value;
      };
      const changes = Object.entries(a.changes ?? {})
        .map(([field, [from, to]]) => `${FIELD_LABELS[field] ?? field}: ${show(field, from)} → ${show(field, to)}`)
        .join("; ");
      return `${a.title ?? ""}: ${changes}`;
    }
    case "retract":
      return `«${a.file}», документов: ${a.affected_documents ?? 0}. Причина: ${a.reason ?? "—"}`;
    case "restore":
      return `«${a.file}», документов: ${a.affected_documents ?? 0}`;
    case "delete":
      return `«${a.file}», удалено документов: ${a.affected_documents ?? 0}. Причина: ${a.reason ?? "—"}`;
    default: {
      const t = a.totals;
      return `файлов ${t.files ?? 0}, новых документов ${t.documents_created ?? 0}, новых версий ${
        t.documents_new_version ?? 0
      }, измерений ${t.measurements ?? 0}`;
    }
  }
}

/** Действия над файлами, документами и фактами пациента. */
export function HistoryPage() {
  const { code = "" } = useParams();
  const { data, isLoading, error, refetch } = useHistory(code);
  const queued = data?.some((a) => a.kind === "extraction" && a.status === "queued");
  useEffect(() => {
    if (!queued) return;
    const timer = window.setInterval(() => void refetch({ cancelRefetch: false }), 1500);
    return () => window.clearInterval(timer);
  }, [queued, refetch]);
  const { data: vocabulary = [] } = useVocabulary();
  const compact = useIsCompact();

  if (isLoading) return <Loader />;
  if (error) return <Text c="red">{error.message}</Text>;
  const rows = data ?? [];

  if (!rows.length) return <Text c="dimmed">В истории карты пока нет записей.</Text>;
  if (compact) {
    return (
      <Stack gap="sm">
        <Title order={3}>История карты</Title>
        {rows.map((a) => (
          <Card key={a.id} withBorder padding="sm">
            <Group justify="space-between" gap="xs" mb={4}>
              <Badge variant="light" color={KINDS[a.kind]?.color ?? "gray"}>
                {KINDS[a.kind]?.label ?? "изменение карты"}
              </Badge>
              <Text size="xs" c="dimmed" style={{ overflowWrap: "anywhere" }}>
                {formatDateTime(a.started_at)} · {a.kind === "fact_review" ? a.agent : AGENTS[a.agent] ?? a.agent}
              </Text>
            </Group>
            <Text size="sm" style={{ overflowWrap: "anywhere" }}>{describe(a, vocabulary)}</Text>
          </Card>
        ))}
      </Stack>
    );
  }

  return (
    <Stack gap="sm">
      <Title order={3}>История карты</Title>
      <Paper withBorder>
        <Table highlightOnHover verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th style={{ whiteSpace: "nowrap" }}>Когда</Table.Th>
              <Table.Th>Действие</Table.Th>
              <Table.Th>Автор</Table.Th>
              <Table.Th>Что изменилось</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((a) => (
              <Table.Tr key={a.id}>
                <Table.Td style={{ whiteSpace: "nowrap" }}>{formatDateTime(a.started_at)}</Table.Td>
                <Table.Td>
                  <Badge variant="light" color={KINDS[a.kind]?.color ?? "gray"}>
                    {KINDS[a.kind]?.label ?? "изменение карты"}
                  </Badge>
                </Table.Td>
                <Table.Td><Text size="sm" maw={180} style={{ overflowWrap: "break-word" }}>
                  {a.kind === "fact_review" ? a.agent : AGENTS[a.agent] ?? a.agent}
                </Text></Table.Td>
                <Table.Td>
                  <Text size="sm" style={{ overflowWrap: "anywhere" }}>{describe(a, vocabulary)}</Text>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Paper>
    </Stack>
  );
}
