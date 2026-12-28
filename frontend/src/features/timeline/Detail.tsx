import { Anchor, Button, Modal, Stack, Text, Title, UnstyledButton } from "@mantine/core";
import { Link } from "react-router-dom";
import { enc } from "../../api/client";
import { useIsMobile } from "../../lib/useIsMobile";
import { factDate, periodLabel, statuses, summary, type Fact } from "../facts/facts";
import { Evidence } from "../facts/Review";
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
        <UnstyledButton key={e.id} className={styles.item} onClick={() => select(e.id)} data-focus={focus?.has(e.id)}>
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
  select,
  close,
}: {
  code: string;
  byId: Map<string, Fact>;
  items: Entry[];
  select: (id: string) => void;
  close: () => void;
}) {
  const mobile = useIsMobile();
  const entry = items.length === 1 ? items[0] : undefined;
  const base = "/patients/" + enc(code);
  const course = entry?.course;
  const fact = entry?.fact;
  const doc = entry?.document;
  return (
    <Modal
      opened={!!items.length}
      onClose={close}
      fullScreen={mobile}
      size="lg"
      title={entry ? lanes[entry.lane] : "Записи на ленте"}
      closeButtonProps={{ "aria-label": "Закрыть" }}
    >
      <Stack gap="sm" style={{ overflowWrap: "anywhere" }}>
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
                <Anchor key={id} component="button" ta="left" size="sm" onClick={() => select(id)}>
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
