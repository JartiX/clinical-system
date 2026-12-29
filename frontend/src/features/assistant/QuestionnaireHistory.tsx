import { Anchor, Paper, Stack, Text, Title } from "@mantine/core";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import type { Measurement } from "../../api/types";
import { formatDate, plural } from "../../lib/format";
import styles from "./Assistance.module.css";

function score(item: Measurement) {
  return item.can_confirm && item.value.complete && !item.value.issues.length && item.value.total !== null
    ? plural(item.value.total, "балл", "балла", "баллов")
    : "Без проверяемой суммы";
}

function history(items: Measurement[]) {
  // У разных редакций могут отличаться формулировки и ключи подсчёта.
  const groups = new Map<string, Measurement[]>();
  for (const item of items) {
    if (item.confirmation_status === "rejected" || !item.sources.length) continue;
    const version = item.instrument_version ?? item.value.instrument_version ?? 1;
    const key = JSON.stringify([item.value.instrument, version, item.code]);
    const rows = groups.get(key) ?? [];
    rows.push(item);
    groups.set(key, rows);
  }
  return [...groups.values()];
}

export function QuestionnaireHistory({ code, data, primary = false }: {
  code: string;
  data: Measurement[] | undefined;
  primary?: boolean;
}) {
  const groups = history(data ?? []).filter(rows => primary || rows.length > 1);
  if (!groups.length && !primary) return null;
  const base = "/patients/" + enc(code);
  return (
    <Paper withBorder p="md" miw={0}>
      <Stack gap="sm">
        <Title order={4}>{primary ? "Результаты опросников" : "Повторные опросники"}</Title>
        <Text size="sm" c="dimmed">Сопоставляются суммы за разные дни в пределах одной версии. По баллам диагноз не ставится.</Text>
        {!groups.length && <Text size="sm">Нет доступных результатов. Отклонённые записи остаются в опросниках.</Text>}
        {groups.map(rows => {
          const first = rows[0];
          const version = first.instrument_version ?? first.value.instrument_version ?? 1;
          const checked = rows.filter(row => row.date && row.confirmation_status === "confirmed" && row.can_confirm);
          const unchecked = rows.filter(row => row.confirmation_status === "unconfirmed" && row.can_confirm);
          const dates = new Set(checked.map(row => row.date));
          const trend = dates.size > 1 && dates.size === checked.length;
          return (
            <details key={first.id} className={styles.observation}>
              <summary>
                {first.value.instrument_name} · версия {version} · {plural(rows.length, "анкета", "анкеты", "анкет")}
                <Text component="span" display="block" mt={4} size="sm" c="var(--mantine-color-text)">
                  {rows.length === 1 ? score(first) + " · " + (first.date ? formatDate(first.date) : "Без даты")
                    : trend ? checked.slice(-3).map(row => score(row) + " (" + formatDate(row.date) + ")").join(" → ")
                    : dates.size < checked.length ? "Есть несколько заполнений за один день"
                    : rows.every(row => !row.can_confirm) ? "Суммы не прошли сверку с ключом"
                      : "Для сравнения нужны подтверждённые суммы за разные дни"}
                </Text>
                {!!unchecked.length && <Text component="span" display="block" mt={4} size="xs" c="dimmed">
                  Ожидают проверки · {unchecked.length}
                </Text>}
                {trend && checked.length > 3 && <Text component="span" display="block" size="xs" c="dimmed">
                  Последние 3 из {checked.length} подтверждённых
                </Text>}
              </summary>
              <Stack gap="xs" mt="xs">
                {rows.map(row => (
                  <Anchor key={row.id} component={Link} to={base + "/measurements?measurement=" + enc(row.id)} size="sm">
                    {row.date ? formatDate(row.date) : "Без даты"} · {score(row)} · {!row.can_confirm ? "Проверить источник" : row.confirmation_status === "confirmed" ? "Проверено" : "На проверке"}
                  </Anchor>
                ))}
              </Stack>
            </details>
          );
        })}
        {primary && <Anchor component={Link} to={base + "/measurements"} size="sm">Открыть все анкеты</Anchor>}
      </Stack>
    </Paper>
  );
}
