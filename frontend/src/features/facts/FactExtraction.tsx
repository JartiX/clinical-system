import { Alert, Anchor, Button, Checkbox, Group, MultiSelect, Paper, Stack, Text } from "@mantine/core";
import { IconTextScan2 } from "@tabler/icons-react";
import { useState } from "react";
import { ContextLinks } from "./ContextLinks";
import { runSummary, type Overview, type useFacts } from "./facts";
import { RetryOptions, type useModelRetry } from "./ModelRetry";

type Props = {
  code: string;
  data: Overview;
  busy: boolean;
  extract: ReturnType<typeof useFacts>["extract"];
  retry: ReturnType<typeof useModelRetry>;
};

export function FactExtraction({ code, data, busy, extract, retry }: Props) {
  const { failed, last_run } = data;
  const [model, setModel] = useState(false);
  const [selection, setSelection] = useState<string[]>([]);
  const plan = retry.allowed;
  const selectedIds = new Set(selection);
  const selectedDocs = plan.filter((item) => selectedIds.has(item.id));
  const parts = selectedDocs.reduce((count, item) => count + item.parts, 0);
  const withModel = model && data.model_available;
  const route = data.model_route === "local" ? "Локальный маршрут" : "Шлюз для синтетики";
  const documentIds = plan.map(item => item.id);
  const options = plan.map((item, index) => ({
    value: item.id,
    label: (index + 1) + ". " + item.title + (item.date ? " · " + item.date : ""),
  }));
  const result = !busy && last_run && runSummary(last_run.status, last_run.report);
  return (
    <Stack gap="sm" mb="sm">
      <Group gap="sm">
        {data.model_available && (plan.length > 0 || model) && (
          <Checkbox
            label="Использовать модель"
            checked={model}
            disabled={busy}
            onChange={(e) => { setModel(e.currentTarget.checked); setSelection(documentIds); }}
          />
        )}
        <Button
          variant={last_run ? "default" : "filled"}
          leftSection={<IconTextScan2 size={18} />}
          loading={extract.isPending}
          disabled={busy || (withModel && (!parts || selectedDocs.length !== selection.length))}
          onClick={() => withModel ? retry.open(selectedDocs, false) : extract.mutate({ use_model: false })}
        >
          {last_run ? "Повторить извлечение" : "Извлечь факты"}
        </Button>
        <ContextLinks code={code} plan={data.model_plan} modelAvailable={data.model_available} busy={busy} />
      </Group>
      {withModel && (
        <Paper withBorder p="sm">
          <Stack gap="xs">
            <Group justify="space-between">
              <Text fw={600} size="sm">{route} · Выбрано документов — {selectedDocs.length} из {plan.length}</Text>
              <Group gap="sm">
                <Anchor component="button" size="sm" disabled={busy} onClick={() => setSelection(documentIds)}>Выбрать все</Anchor>
                <Anchor component="button" size="sm" disabled={busy} onClick={() => setSelection([])}>Снять выбор</Anchor>
              </Group>
            </Group>
            <MultiSelect label="Документы для модели" searchable clearable disabled={busy}
              data={options}
              value={selection} onChange={setSelection} placeholder={selection.length ? undefined : "Выберите документы"}
              styles={{ pill: { maxWidth: "100%", height: "auto" }, input: { overflowWrap: "anywhere" } }} />
            <Text size="sm" c="dimmed">
              Модель обработает выбранные документы с начала. Частей текста — {parts}.
              {data.model_review && " Для каждой части предусмотрена сверка смысла. При сбое она может повториться один раз."}
              {" Связи между фрагментами этих документов подбираются автоматически. Для этого может потребоваться до 3 дополнительных запросов."}
              {data.model_route === "synthetic" && " Текст будет отправлен через OpenRouter. Запросы оплачиваются по тарифу модели."}
            </Text>
          </Stack>
        </Paper>
      )}
      {!busy && !failed && last_run?.status === "done" && <Text size="xs" c="dimmed">
        Последнее извлечение · {result}
      </Text>}
      {!busy && !!last_run?.report.review_incomplete && <Alert color="orange">
        Дополнительная сверка смысла не завершилась для части фрагментов ({last_run.report.review_incomplete}).
        Извлечённые сведения сохранены для проверки по источнику.
      </Alert>}
      {!busy && !!last_run?.report.masked_parts && <Text size="sm" c="dimmed">
        Строки с возможными личными данными скрыты от модели. Проверьте их в исходных документах.
      </Text>}
      {extract.error && <Alert color="red">{extract.error.message}</Alert>}
      {!busy && last_run &&
      (last_run.status !== "done" || failed > 0) && (
        <Group gap="xs">
          <Text size="sm" role="status" c={last_run.status === "done" ? "dimmed" : "orange"}>
            {result}
          </Text>
        </Group>
      )}
      {!busy && data.model_available && data.model_failed > 0 && <RetryOptions plan={retry} />}
    </Stack>
  );
}
