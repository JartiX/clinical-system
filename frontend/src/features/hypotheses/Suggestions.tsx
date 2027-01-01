import { Alert, Anchor, Button, Group, Modal, Paper, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { enc, http } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { type Decision, endpoint, type Guideline, initialDecision } from "./board";
import { Arguments, eligibleForSuggestion, EvidencePicker, type Observation } from "./Evidence";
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
  const selectionKey = ["suggestionSelection", code];
  const { data: previousSelection } = useQuery<Decision>({
    queryKey: selectionKey, initialData: initialDecision, enabled: false, gcTime: Infinity,
  });
  const [selection, setLocal] = useState(previousSelection);
  const setSelection = (next: Decision) => {
    if (request.isPending) return;
    request.reset();
    setLocal(next);
    client.setQueryData(selectionKey, next);
  };
  const staleFacts = selection.pro.filter((id) => !evidence.some((row) => row.id === id && eligibleForSuggestion(row)));
  const archived = selection.guideline_ids.some((id) => !items.some((item) => item.id === id && item.is_current));
  const repeats = evidence.filter(row => selection.pro.includes(row.id))
    .flatMap(row => (row.fact?.comparisons ?? []).filter(group => group.decision !== "separate").map(group => group.id));
  const duplicate = repeats.find((key, index) => repeats.indexOf(key) !== index);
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
              Выберите проверенные факты и пункты рекомендаций нажатием на карточки.
              Модель сопоставит только ваш выбор и предложит до шести вариантов для проверки.
              Диагноз она не ставит. Решение принимает врач.
            </Text>
            <fieldset disabled={request.isPending} inert={request.isPending} style={{ padding: 0, minWidth: 0, border: 0 }}>
              <Stack>
                <Title order={4}>Факты и анкеты</Title>
                {!!staleFacts.length && (
                  <Alert color="orange">
                    Выбранные основания больше недоступны для модели · {staleFacts.length}.
                    <Button size="xs" variant="subtle" onClick={() =>
                      setSelection({ ...selection, pro: selection.pro.filter((id) => !staleFacts.includes(id)) })
                    }>Снять недоступные</Button>
                  </Alert>
                )}
                <EvidencePicker evidence={evidence} decision={selection} onChange={setSelection} suggest />
                {duplicate && <Alert color="orange">
                  Выбраны записи, которые могут описывать одно событие. Оставьте одну или{" "}
                  <Anchor inherit component={Link} to={"/patients/" + enc(code) + "/facts?comparison=" + enc(duplicate)}>
                    сверьте их в разделе «Повторы»
                  </Anchor>. Выбор сохранится в этой вкладке.
                </Alert>}
                <Title order={4}>Рекомендации</Title>
                {archived && <Alert color="orange">Снимите ссылки на архивные или недоступные пункты.</Alert>}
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
            <Text size="sm" c="dimmed">
              Модель получит коды и значения, относительные сроки и тексты выбранных пунктов.
              Цитаты из карты и комментарии врача останутся в системе.
            </Text>
            <Text size="sm" aria-live="polite">
              Выбрано фактов · {selection.pro.length} из 20. Пунктов · {selection.guideline_ids.length} из 8.
              {duplicate && " Сначала сверьте повтор или снимите одно из совпадающих оснований."}
            </Text>
            <Group>
              <Button
                disabled={!selection.pro.length || !selection.guideline_ids.length || !!staleFacts.length || archived || !!duplicate}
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
