import { Alert, Button, Group, Modal, Paper, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { type Decision, endpoint, type Guideline, initialDecision } from "./board";
import { Arguments, EvidencePicker, type Observation } from "./Evidence";
import { Attached, Library } from "./Guidelines";
import styles from "./Workspace.module.css";

type Reply = { suggestions: Decision[]; discarded: number; error?: string };
export function Suggestions({
  code,
  evidence,
  items,
  close,
  choose,
}: {
  code: string;
  evidence: Observation[];
  items: Guideline[];
  close: () => void;
  choose: (value: Decision) => void;
}) {
  const mobile = useIsMobile();
  const client = useQueryClient();
  const pendingKey = ["suggestions", code];
  const { data: previous } = useQuery<Reply | null>({
    queryKey: pendingKey, initialData: null, enabled: false, gcTime: Infinity,
  });
  const [selection, setSelection] = useState(initialDecision);
  const request = useMutation({
    mutationFn: () =>
      http.post<Reply>(endpoint(code) + "/suggest", {
        fact_ids: selection.pro,
        guideline_ids: selection.guideline_ids,
      }),
    onSuccess: reply => {
      if (reply.suggestions.length) client.setQueryData(pendingKey, reply);
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["patient", code, "history"] }),
  });
  const result = previous ?? request.data;
  return (
    <Modal
      size="xl"
      opened
      fullScreen={mobile}
      title="Предложения для проверки"
      onClose={() => !request.isPending && close()}
      closeButtonProps={{ "aria-label": "Закрыть" }}
    >
      <Stack className={styles.page}>
        {result && !result.error ? (
          <>
            <Text size="sm">
              Проверенных по ссылкам предложений · {result.suggestions.length}. Отброшено · {result.discarded}. Ничего
              не добавлено в карту. Сверьте смысл и основания перед сохранением.
            </Text>
            {!result.suggestions.length && (
              <Alert>Нет предложений с подходящими основаниями. Проверьте набор фактов и пунктов.</Alert>
            )}
            {result.suggestions.map((record, i) => (
              <Paper key={i} withBorder p="md">
                <Stack gap="sm">
                  <Title order={4}>{record.title}</Title>
                  <Text size="sm">{record.description}</Text>
                  <Arguments code={code} record={record} evidence={evidence} />
                  <Attached items={items} ids={record.guideline_ids} />
                  <Text size="sm">Уточнить · {record.missing}</Text>
                  <Button onClick={() => {
                    const rest = result.suggestions.filter((_, n) => n !== i);
                    client.setQueryData(pendingKey, rest.length ? { ...result, suggestions: rest } : null);
                    choose(record);
                  }}>Открыть в редакторе</Button>
                </Stack>
              </Paper>
            ))}
            <Button variant="default" onClick={() => {
              client.setQueryData(pendingKey, null);
              request.reset();
            }}>
              {result.suggestions.length ? "Очистить предложения и изменить выбор" : "Изменить выбор"}
            </Button>
          </>
        ) : (
          <>
            <Text size="sm">
              Выберите до 20 проверенных фактов и до 8 пунктов. Модель получит коды и значения, относительные сроки и
              тексты выбранных рекомендаций. Цитаты из карты и комментарии врача останутся в системе.
            </Text>
            <fieldset disabled={request.isPending} style={{ padding: 0, minWidth: 0, border: 0 }}>
              <Stack>
                <Title order={4}>Факты · {selection.pro.length}</Title>
                <EvidencePicker evidence={evidence} decision={selection} onChange={setSelection} suggest />
                <Title order={4}>Рекомендации</Title>
                <Library
                  items={items}
                  selected={selection.guideline_ids}
                  max={8}
                  onSelect={(ids) => setSelection({ ...selection, guideline_ids: ids })}
                />
                <Attached
                  ids={selection.guideline_ids}
                  items={items}
                  remove={(id) =>
                    setSelection({ ...selection, guideline_ids: selection.guideline_ids.filter((k) => k !== id) })
                  }
                />
              </Stack>
            </fieldset>
            {(request.error || result?.error) && <Alert color="red">{request.error?.message ?? result?.error}</Alert>}
            <Group>
              <Button
                disabled={!selection.pro.length || !selection.guideline_ids.length}
                loading={request.isPending}
                onClick={() => request.mutate()}
              >
                Запросить предложения
              </Button>
              <Text c="dimmed" size="xs">
                Вызов может быть платным
              </Text>
            </Group>
          </>
        )}
      </Stack>
    </Modal>
  );
}
