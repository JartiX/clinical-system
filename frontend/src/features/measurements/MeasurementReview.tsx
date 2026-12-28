import { Alert, Button, Group, Stack, Text, Textarea } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, enc, http } from "../../api/client";
import type { Measurement } from "../../api/types";
import { formatDate } from "../../lib/format";

type Status = "confirmed" | "rejected";

export function MeasurementReview({ m, code }: { m: Measurement; code: string }) {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [decision, setDecision] = useState<Status>();
  const [note, setNote] = useState("");
  const first = m.confirmation_status === "unconfirmed";
  const required = !first || decision === "rejected";
  const refresh = () => client.invalidateQueries({ queryKey: ["patient", code] });
  const review = useMutation({
    mutationFn: (status: Status) =>
      http.post<{ id: string; version: number; status: Status }>(
        "/api/patients/" + enc(code) + "/measurements/" + enc(m.id) + "/review",
        { version: m.version, status, note: note.trim() || undefined },
      ),
    onSuccess: () => {
      void refresh();
    },
  });
  const save = (status: Status) =>
    review.mutate(status, {
      // Ссылка изменяется только пока врач остаётся на открытой карте.
      onSuccess: (result) => {
        if (params.get("measurement") === m.id) setParams({ measurement: result.id }, { replace: true });
        notifications.show({
          color: result.status === "confirmed" ? "teal" : "gray",
          message: m.value.instrument_name + (result.status === "confirmed" ? " · Подтверждено" : " · Отклонено"),
        });
      },
    });
  if (review.isSuccess)
    return (
      <Text size="sm" role="status">
        Решение сохранено. Обновляем карту…
      </Text>
    );
  const stale = review.error instanceof ApiError && [404, 409].includes(review.error.status);
  if (!decision)
    return (
      <Stack gap="xs">
        {!m.can_confirm && (
          <Text size="sm" c="dimmed">
            Подтвердить сумму можно только для полной анкеты с ключом подсчёта и без замечаний.
          </Text>
        )}
        <Group gap="xs">
          {m.can_confirm && m.confirmation_status !== "confirmed" && (
            <Button size="sm" variant="light" onClick={() => setDecision("confirmed")}>
              {first ? "Подтвердить" : "Пересмотреть и подтвердить"}
            </Button>
          )}
          {m.confirmation_status !== "rejected" && (
            <Button size="sm" variant="subtle" color="red" onClick={() => setDecision("rejected")}>
              {first ? "Отклонить" : "Пересмотреть и отклонить"}
            </Button>
          )}
        </Group>
      </Stack>
    );
  return (
    <Stack gap="xs">
      <Text fw={600} size="sm">
        {decision === "confirmed" ? "Подтвердить" : "Отклонить"} результат · {m.value.instrument_name}
        {" · "}
        {m.date ? formatDate(m.date) : "Без даты"}
        {m.value.total != null && " · Сумма " + m.value.total}
      </Text>
      <Text size="sm" c="dimmed">
        {decision === "confirmed"
          ? "Результат станет доступен для обоснования гипотез."
          : "Результат исчезнет с ленты и останется в опросниках."}{" "}
        Ответы и сумма сохранятся.
      </Text>
      <Textarea
        label={required ? "Причина решения" : "Комментарий"}
        required={required}
        maxLength={2000}
        value={note}
        onChange={(event) => setNote(event.currentTarget.value)}
        disabled={review.isPending}
        autosize
        minRows={2}
        maxRows={6}
      />
      {review.error && <Alert color="red">{review.error.message}</Alert>}
      <Group gap="xs">
        {stale ? (
          <Button onClick={() => void refresh()}>Обновить карту</Button>
        ) : (
          <Button
            loading={review.isPending}
            disabled={required && !note.trim()}
            color={decision === "rejected" ? "red" : undefined}
            onClick={() => save(decision)}
          >
            Сохранить решение
          </Button>
        )}
        <Button
          variant="default"
          disabled={review.isPending}
          onClick={() => {
            review.reset();
            setDecision(undefined);
            setNote("");
          }}
        >
          Отмена
        </Button>
      </Group>
    </Stack>
  );
}
