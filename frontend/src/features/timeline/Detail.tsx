import { Anchor, Button, Modal, Stack, Text, Title, UnstyledButton } from "@mantine/core";
import { IconChevronLeft } from "@tabler/icons-react";
import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { factDate, periodLabel, statuses, summary, type Fact } from "../facts/facts";
import { Evidence } from "../facts/FactEvidence";
import { RelatedHypotheses } from "../hypotheses/RelatedHypotheses";
import { MeasurementCard } from "../measurements/MeasurementCard";
import { caption, lanes, type Entry } from "./entries";
import styles from "./Timeline.module.css";

export function EntryList({
  items,
  select,
  focus,
}: {
  items: Entry[];
  select: (id: string) => void;
  focus?: Set<string>;
}) {
  return (
    <Stack gap={0}>
      {items.map((e) => (
        <UnstyledButton
          key={e.id}
          data-entry={e.id}
          className={styles.item}
          onClick={() => select(e.id)}
          data-focus={focus?.has(e.id)}
        >
          <Text size="xs" c="dimmed">
            {lanes[e.lane]}
          </Text>
          <Text size="sm">{caption(e)}</Text>
        </UnstyledButton>
      ))}
    </Stack>
  );
}

export function Detail({
  code,
  byId,
  items,
  index,
  group,
  close,
}: {
  code: string;
  byId: Map<string, Fact>;
  items: Entry[];
  index: Map<string, Entry>;
  group: boolean;
  close: () => void;
}) {
  const mobile = useIsMobile();
  const body = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const origin = useRef<{ id: string; top: number } | null>(null);
  const [childId, setChildId] = useState<string>();
  const parent = group ? undefined : items[0];
  const child = group
    ? items.find((item) => item.id === childId)
    : childId && parent?.course?.fact_ids.includes(childId) ? index.get(childId) : undefined;
  if (childId && !child) setChildId(undefined);
  const select = (id: string) => {
    origin.current = { id, top: body.current?.closest('[role="dialog"]')?.scrollTop ?? 0 };
    setChildId(id);
  };
  useLayoutEffect(() => {
    const dialog = body.current?.closest('[role="dialog"]');
    if (dialog && childId) {
      dialog.scrollTop = 0;
      back.current?.focus({ preventScroll: true });
    } else if (dialog && origin.current) {
      const { id, top } = origin.current;
      dialog.scrollTop = top;
      const buttons = dialog.querySelectorAll<HTMLButtonElement>("button[data-entry]");
      Array.from(buttons).find((button) => button.dataset.entry === id)?.focus({ preventScroll: true });
      origin.current = null;
    }
  }, [childId]);
  const entry = child ?? parent;
  const base = "/patients/" + enc(code);
  const course = entry?.course;
  const fact = entry?.fact;
  const doc = entry?.document;
  return (
    <Modal
      opened={!!items.length}
      transitionProps={{ duration: 0 }}
      onClose={close}
      fullScreen={mobile}
      size="lg"
      title={entry ? lanes[entry.lane] : "Записи на ленте"}
      closeButtonProps={{ "aria-label": "Закрыть" }}
    >
      <Stack ref={body} gap="sm" style={{ overflowWrap: "anywhere" }}>
        {child && (
          <Button
            ref={back}
            variant="subtle"
            w="fit-content"
            size="sm"
            px="xs"
            leftSection={<IconChevronLeft size={16} />}
            onClick={() => setChildId(undefined)}
          >
            {group ? "К списку записей" : "К курсу"}
          </Button>
        )}
        {!entry && <EntryList items={items} select={select} />}
        {fact && (
          <>
            <Evidence fact={fact} code={code} showRelated={false} />
            <Button component={Link} to={base + "/facts?fact=" + enc(fact.id)} variant="light" w="fit-content">
              Открыть в фактах
            </Button>
            <RelatedHypotheses code={code} factId={fact.id} verified={entry?.verified} />
          </>
        )}
        {doc && (
          <>
            <Title order={4}>{doc.title}</Title>
            <Text size="sm">
              {doc.doc_type_label} · {entry.date}
            </Text>
            {doc.needs_review && (
              <Text c="orange" size="sm">
                Документ требует проверки
              </Text>
            )}
            <Anchor component={Link} to={base + "/documents/" + enc(doc.id)}>
              Открыть документ
            </Anchor>
          </>
        )}
        {entry?.measurement && <MeasurementCard m={entry.measurement} code={code} onTimeline />}
        {course && (
          <>
            <Title order={4}>
              {course.label} · {course.basis === "actual" ? "Фактический приём" : "Назначение"}
            </Title>
            <Text size="sm">
              {periodLabel(course, byId)}
              {course.dates_estimated && " (окончание расчётное)"}
            </Text>
            {!entry.verified && (
              <Text size="sm" c="orange">
                Есть непроверенные сведения
              </Text>
            )}
            {course.reason && <Text size="sm">Причина отмены — {course.reason}</Text>}
            {course.periods.map((p, index) => (
              <Text size="sm" key={index} fw={entry.period === p ? 700 : 400}>
                {p.dose} {p.frequency} · {periodLabel(p, byId)}
                {course.dates_estimated && p.end === course.end && " (окончание расчётное)"}
              </Text>
            ))}
            <Title order={5}>Основания курса</Title>
            {course.fact_ids.map((id) => {
              const f = byId.get(id)!;
              return (
                <Anchor key={id} data-entry={id} component="button" ta="left" size="sm" onClick={() => select(id)}>
                  {factDate(f)} · {summary(f)} · {statuses[f.status]}
                </Anchor>
              );
            })}
          </>
        )}
      </Stack>
    </Modal>
  );
}
