import { Alert, Anchor, Badge, Button, Divider, Group, Paper, Stack, Text, Title, UnstyledButton } from "@mantine/core";
import { IconTimeline } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { formatDateTime } from "../../lib/format";
import { statusLabels, values, type Decision, type Guideline, type Hypothesis, type Revision } from "./board";
import { Arguments, type Observation } from "./Evidence";
import { Attached } from "./GuidelinePassages";
import styles from "./Workspace.module.css";

const statusColors = { proposed: "blue", accepted: "teal", rejected: "gray", needs_data: "yellow" };

function State({ record }: { record: Hypothesis | Revision }) {
  if ("needs_review" in record && record.needs_review)
    return (
      <Badge variant="light" color="orange" tt="none">
        Пересмотреть
      </Badge>
    );
  return (
    <Badge variant="light" color={statusColors[record.status]} tt="none">
      {statusLabels[record.status]}
    </Badge>
  );
}

function Details({
  code,
  record,
  evidence,
  items,
  current,
}: {
  code: string;
  record: Revision;
  evidence: Observation[];
  items: Guideline[];
  current?: Hypothesis;
}) {
  const links = [...record.pro, ...record.contra].filter(
    (id) => evidence.some((e) => e.id === id) && !current?.stale_fact_ids.includes(id),
  );
  return (
    <Stack gap="sm" className={styles.page}>
      <Group gap="xs">
        <State record={record} />
        <Text size="xs" c="dimmed">
          Версия {record.version} · {record.author} · {formatDateTime(record.updated_at)}
        </Text>
      </Group>
      <Title order={4}>{record.title}</Title>
      {current?.needs_review && (
        <Alert color="orange" title="Изменились основания">
          Предыдущее решение «{statusLabels[current.status]}». Проверьте устаревшие факты и редакции рекомендаций до
          повторного решения.
        </Alert>
      )}
      {record.description && (
        <Text className={styles.body} size="sm">
          {record.description}
        </Text>
      )}
      <Divider />
      <Arguments code={code} record={record} evidence={evidence} current={current} />
      {!!links.length && (
        <Anchor component={Link} size="sm" to={"/patients/" + enc(code) + "/timeline?facts=" + links.join(",")}>
          <Group gap={6} component="span">
            <IconTimeline size={17} />
            Показать основания на ленте
          </Group>
        </Anchor>
      )}
      <Divider />
      <Text size="sm" fw={600}>
        Клинические рекомендации · {record.guideline_ids.length}
      </Text>
      {record.guideline_ids.length ? (
        <Attached items={items} ids={record.guideline_ids} />
      ) : (
        <Text size="sm" c="dimmed">
          Пункты ещё не выбраны
        </Text>
      )}
      {(record.missing || record.next_step) && (
        <div className={styles.columns}>
          {record.missing && (
            <div>
              <Text size="sm" fw={600}>
                Чего не хватает
              </Text>
              <Text size="sm" className={styles.body}>
                {record.missing}
              </Text>
            </div>
          )}
          {record.next_step && (
            <div>
              <Text size="sm" fw={600}>
                Следующий шаг
              </Text>
              <Text size="sm" className={styles.body}>
                {record.next_step}
              </Text>
            </div>
          )}
        </div>
      )}
      {record.rationale && (
        <div>
          <Text size="sm" fw={600}>
            Обоснование решения
          </Text>
          <Text className={styles.body} size="sm">
            {record.rationale}
          </Text>
        </div>
      )}
      {record.origin === "model" && (
        <Text size="xs" c="dimmed">
          Исходное предложение модели · решение сохраняет врач
        </Text>
      )}
    </Stack>
  );
}

export function HypothesisRecords({ code, rows, current, evidence, items, hasDraft, open, select }: {
  code: string;
  rows: Hypothesis[];
  current: Hypothesis;
  evidence: Observation[];
  items: Guideline[];
  hasDraft: boolean;
  open: (record: Hypothesis, initial?: Decision) => void;
  select: (id: string) => void;
}) {
  return (
    <div className={styles.split}>
      <div className={styles.panel}>
        {rows.map((h) => (
          <UnstyledButton
            key={h.id}
            className={styles.item}
            data-active={current.id === h.id}
            onClick={() => select(h.id)}
          >
            <Stack gap={6}>
              <State record={h} />
              <Text size="sm" fw={600}>
                {h.title}
              </Text>
              <Text c="dimmed" size="xs">
                За {h.pro.length} · Против {h.contra.length} · Пунктов КР {h.guideline_ids.length}
              </Text>
            </Stack>
          </UnstyledButton>
        ))}
      </div>
      <Paper withBorder p="md" key={current.id + "-" + current.version} className={styles.page}>
        <Details record={current} current={current} code={code} evidence={evidence} items={items} />
        <Group mt="md" gap="xs">
          <Button onClick={() => open(current)}>
            {hasDraft ? "Продолжить правку" : "Пересмотреть решение"}
          </Button>
        </Group>
        {current.history.length > 1 && (
          <details className={styles.detail}>
            <summary>Прежние версии · {current.history.length - 1}</summary>
            {current.history
              .slice(0, -1)
              .reverse()
              .map((v) => (
                <details key={v.version} className={styles.detail}>
                  <summary>
                    Версия {v.version} · {formatDateTime(v.updated_at)} · {v.author}
                  </summary>
                  <Details record={v} code={code} items={items} evidence={evidence} />
                  <Button
                    variant="light"
                    size="xs"
                    mt="sm"
                    disabled={hasDraft}
                    onClick={() => open(current, { ...values(v), status: "proposed", rationale: "" })}
                  >
                    Взять за основу новой версии
                  </Button>
                </details>
              ))}
          </details>
        )}
      </Paper>
    </div>
  );
}
