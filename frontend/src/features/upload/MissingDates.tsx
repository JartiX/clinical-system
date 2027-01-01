import { Alert, Button, Group, Stack, Text } from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { useMutation } from "@tanstack/react-query";
import { useSingleAction } from "../../lib/useSingleAction";
import { useScopedNotice } from "../../lib/useScopedNotice";
import { IconCalendarQuestion } from "@tabler/icons-react";
import { useState } from "react";
import { useUpdateDocument } from "../../api/queries";
import type { IngestReport } from "../../api/types";
import { DATE_NOTE_CODES } from "../../lib/format";

/** Документы из отчёта, у которых дата не найдена или требует проверки: дату можно указать сразу. */
export function MissingDates({ report }: { report: IngestReport }) {
  const update = useUpdateDocument();
  const candidates = report.files
    .flatMap((f) => f.documents)
    .filter((d) => d.action !== "unchanged" && d.notes.some((n) => DATE_NOTE_CODES.has(n.code)));
  const [dates, setDates] = useState<Record<string, string | null>>(() =>
    Object.fromEntries(candidates.map((d) => [d.id, d.date])),
  );
  const [saved, setSaved] = useState<Set<string>>(new Set());

  const pending = candidates.filter((d) => !saved.has(d.id));
  const changed = pending.flatMap(document => {
    const date = dates[document.id];
    return date && date !== document.date ? [{ id: document.id, date }] : [];
  });
  const { notify, dismiss } = useScopedNotice(report.patient);
  const batch = useMutation({
    mutationFn: async (entries: { id: string; date: string }[]) => {
      for (const { id, date } of entries) {
        await update.mutateAsync({ id, patch: { doc_date: date } });
        setSaved(previous => new Set(previous).add(id));
      }
      return entries.length;
    },
  });
  const saveOnce = useSingleAction(batch);
  if (!candidates.length) return null;

  const save = () => {
    if (!changed.length || batch.isPending) return;
    dismiss();
    saveOnce(changed, {
      onSuccess: count => notify({ color: "green", message: `Сохранено дат: ${count}` }),
    });
  };

  return (
    <Alert color="orange" icon={<IconCalendarQuestion />} title="Укажите даты документов">
      <Stack gap="xs">
        <Text size="sm">
          Даты нужны, чтобы привязать к календарю сведения вроде «месяц назад». Можно пропустить и указать позже в
          карточке документа.
        </Text>
        {candidates.map((d) => (
          <Group key={d.id} justify="space-between" gap="xs">
            <Text size="sm" style={{ flex: "1 1 12rem", minWidth: 0 }}>
              {d.title}
            </Text>
            {saved.has(d.id) ? (
              <Text size="sm" c="green">
                сохранено
              </Text>
            ) : (
              <DateInput
                w={{ base: "100%", xs: 170 }}
                size="xs"
                placeholder="ДД.ММ.ГГГГ"
                valueFormat="DD.MM.YYYY"
                value={dates[d.id]}
                disabled={batch.isPending}
                onChange={v => {
                  if (batch.isError) batch.reset();
                  setDates(previous => ({ ...previous, [d.id]: v }));
                }}
                clearable
              />
            )}
          </Group>
        ))}
        {batch.error && <Alert color="red" title="Не сохранено">{batch.error.message}</Alert>}
        {pending.length > 0 && (
          <Group justify="flex-end">
            <Button size="xs" onClick={save} loading={batch.isPending} disabled={!changed.length}>
              Сохранить даты
            </Button>
          </Group>
        )}
      </Stack>
    </Alert>
  );
}
